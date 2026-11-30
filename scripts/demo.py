"""Exercise the canonical scenario through HTTP, including replay."""
import json
import httpx
from pathlib import Path

fixture = json.loads((Path(__file__).resolve().parents[1] / "fixtures/canonical.json").read_text())
with httpx.Client(base_url="http://127.0.0.1:8000", timeout=30) as client:
    importer = {"Authorization": "Bearer synthetic-importer-token"}
    reviewer = {"Authorization": "Bearer synthetic-reviewer-token"}
    def post(path, payload, headers=importer):
        r = client.post(path, json=payload, headers=headers)
        r.raise_for_status()
        return r.json()
    run = post("/v1/reconciliations", {"issuer": "demo_issuer", "invoice_id": "inv_jul_001"})
    finding = client.get("/v1/findings/f_wrong", headers=importer).json()
    preview = post("/v1/findings/f_wrong/proposals", {"expected_evidence_digest": finding["evidence_digest"]})
    decision = {"decision": "approve", "request_key": "demo-approval-1", "expected_proposal_hash": preview["proposal_hash"]}
    first = post("/v1/proposals/p_wrong/decisions", decision, reviewer)
    for group in fixture:
        post("/v1/imports", group)
    replay = post("/v1/reconciliations", {"issuer": "demo_issuer", "invoice_id": "inv_jul_001"})
    repeated = post("/v1/proposals/p_wrong/decisions", {**decision, "request_key": "demo-approval-2"}, reviewer)
    assert first["adjustment_id"] == repeated["adjustment_id"] == "adj_wrong"
    assert run["totals"] == replay["totals"]
    print(json.dumps({"initial": run, "preview": preview, "approval": first, "replay": replay, "repeated_approval": repeated}, indent=2))
