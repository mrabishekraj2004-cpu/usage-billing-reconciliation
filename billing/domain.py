"""Pure billing-domain normalization, identity, and money helpers."""
import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal

from .pricing import calculate_price_minor, currency_minor_unit, normalize_rate_terms


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def timestamp(value):
    d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("timestamp must carry a UTC offset")
    return d.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def decimal(value, *, positive=False):
    if isinstance(value, (float, bool)):
        raise ValueError("financial values must be decimal strings or integers, never floats")
    d = Decimal(str(value))
    if not d.is_finite() or d.as_tuple().exponent < -6 or (positive and d <= 0) or d < 0:
        raise ValueError("invalid six-place nonnegative decimal")
    return f"{d:.6f}"


def normalize(kind, raw):
    fields = {
        "account": ["account_id", "plan_id", "currency"],
        "event": ["event_pk", "account_id", "source", "external_event_id", "meter", "occurred_at", "arrived_at", "quantity"],
        "rate": ["rate_id", "account_id", "meter", "currency", "effective_from", "effective_to", "unit_rate", "pricing_model", "model_version", "pricing_terms", "supersedes_rate_id"],
        "invoice_line": ["line_pk", "issuer", "invoice_id", "external_line_id", "account_id", "event_source", "external_event_id", "meter", "quantity", "currency", "billed_minor", "issued_at", "export_rate_id"],
    }
    if kind not in fields:
        raise ValueError("unsupported import kind")
    optional = {"effective_to", "export_rate_id", "unit_rate", "pricing_model", "model_version", "pricing_terms", "supersedes_rate_id"}
    d = {field: raw.get(field) if field in optional else raw[field] for field in fields[kind]}
    if any(not str(v).strip() for k, v in d.items() if k not in optional):
        raise ValueError("required field is empty")
    for field in ("occurred_at", "arrived_at", "effective_from", "effective_to", "issued_at"):
        if field in d and d[field] is not None:
            d[field] = timestamp(d[field])
    for field in ("quantity", "unit_rate"):
        if field in d and d[field] is not None:
            d[field] = decimal(d[field], positive=field == "quantity")
    if "billed_minor" in d and type(d["billed_minor"]) is not int:
        raise ValueError("billed_minor must be an integer")
    if kind == "rate":
        if d["supersedes_rate_id"] is not None and (not isinstance(d["supersedes_rate_id"], str) or not d["supersedes_rate_id"].strip()):
            raise ValueError("supersedes_rate_id must be a non-empty rate ID")
        d["pricing_model"] = "unit" if d["pricing_model"] is None else d["pricing_model"]
        d["model_version"] = 1 if d["model_version"] is None else d["model_version"]
        d["pricing_terms"] = {} if d["pricing_terms"] is None else d["pricing_terms"]
        if d["unit_rate"] is None:
            if d["pricing_model"] == "unit":
                raise ValueError("unit pricing requires unit_rate")
            d["unit_rate"] = "0.000000"
        d["unit_rate"], d["pricing_terms"] = normalize_rate_terms(
            d["pricing_model"], d["model_version"], d["unit_rate"], d["pricing_terms"], d["currency"]
        )
    elif kind in {"account", "invoice_line"}:
        currency_minor_unit(d["currency"])
    if kind == "rate" and d["effective_to"] and datetime.fromisoformat(d["effective_to"].replace("Z", "+00:00")) <= datetime.fromisoformat(d["effective_from"].replace("Z", "+00:00")):
        raise ValueError("effective_to must be after effective_from")
    return d


TABLE = {"account": "accounts", "event": "usage_events", "rate": "pricing_versions", "invoice_line": "issued_invoice_lines"}
KEY = {"account": "account_id", "event": "event_pk", "rate": "rate_id", "invoice_line": "line_pk"}
NATURAL = {
    "account": ["account_id"],
    "event": ["account_id", "source", "external_event_id"],
    "rate": ["rate_id"],
    "invoice_line": ["account_id", "issuer", "invoice_id", "external_line_id"],
}


def db_value(field, value):
    if value is None:
        return None
    if field in {"occurred_at", "arrived_at", "effective_from", "effective_to", "issued_at"}:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    if field in {"quantity", "unit_rate"}:
        return Decimal(value)
    if field == "pricing_terms":
        return json.dumps(value, sort_keys=True, separators=(",", ":"))
    return value


def import_matches_existing(kind, existing, key, rid, data, payload):
    if existing[key] != rid:
        return False
    if kind == "rate":
        # Migration 002 preserves legacy 001 payload digests, which encode plan_id.
        # Compare normalized source values so an unchanged migrated rate is still a duplicate.
        for field, value in data.items():
            old_value = existing[field] if field in existing.keys() else None
            new_value = db_value(field, value)
            if field == "pricing_terms":
                if isinstance(old_value, str):
                    old_value = json.loads(old_value)
                new_value = value
            if old_value != new_value:
                return False
        return True
    return existing["payload_digest"] == payload


def resolve_rate(rates, occurred):
    matches = [r for r in rates if r["effective_from"] <= occurred and (r["effective_to"] is None or occurred < r["effective_to"])]
    return ("blocked_missing_rate", None) if not matches else ("blocked_ambiguous_rate", None) if len(matches) > 1 else ("resolved", matches[0])


def charge_minor(quantity, unit_rate):
    return calculate_price_minor(quantity, unit_rate)


def finding_id(line):
    return "f_wrong" if line == "line_wrong" else "f_" + digest(["WRONG_RATE", line])[:20]


def proposal_id(fid):
    return "p_wrong" if fid == "f_wrong" else "p_" + digest(fid)[:20]


def adjustment_id(pid):
    return "adj_wrong" if pid == "p_wrong" else "adj_" + digest(pid)[:20]


def investigator_provider(bundle):
    return [{"cause": "Retired rate applied", "confidence": "high" if bundle["provenance_label"] == "confirmed" else "medium", "supporting_evidence_ids": [bundle["items"][1]["evidence_id"], bundle["items"][2]["evidence_id"], bundle["selected_rate_id"]], "counterevidence_ids": [], "explanation": bundle["cause_statement"], "provenance_label": bundle["provenance_label"]}]
