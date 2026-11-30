"""Seed through POST /v1/imports. Use a fresh database for --no-provenance."""
import argparse
import copy
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
import httpx

parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://127.0.0.1:8000")
parser.add_argument("--no-provenance", action="store_true")
args = parser.parse_args()
fixture = json.loads((Path(__file__).resolve().parents[1] / "fixtures/canonical.json").read_text())
if args.no_provenance:
    fixture = copy.deepcopy(fixture)
    next(r for r in fixture[-1]["records"] if r["line_pk"] == "line_wrong")["export_rate_id"] = None
mode = os.environ.get("BILLING_AUTH_MODE", "oidc").strip().lower()
seed_token = os.environ.get("BILLING_SEED_TOKEN", "").strip()
if mode in {"local", "test"}:
    seed_token = seed_token or os.environ.get("DEMO_IMPORTER_TOKEN", "synthetic-importer-token")
elif mode == "oidc" and not seed_token:
    parser.error("BILLING_AUTH_MODE=oidc requires a short-lived Auth0 importer token in BILLING_SEED_TOKEN")
elif mode == "oidc":
    target = urlsplit(args.url)
    origin = f"{target.scheme}://{target.netloc}".rstrip("/")
    configured_origin = os.environ.get("PUBLIC_ORIGIN", "").strip().rstrip("/")
    if target.scheme != "https" or not target.netloc or target.username or target.password or target.path not in {"", "/"} or target.query or target.fragment:
        parser.error("OIDC seed requests require an HTTPS origin URL without a path")
    if configured_origin and origin != configured_origin:
        parser.error("OIDC seed URL must match PUBLIC_ORIGIN")
    args.url = origin
elif mode != "oidc":
    parser.error("BILLING_AUTH_MODE must be oidc, local, or test")
with httpx.Client(base_url=args.url, headers={"Authorization": f"Bearer {seed_token}"}, timeout=30) as client:
    for group in fixture:
        response = client.post("/v1/imports", json=group)
        response.raise_for_status()
        print(group["kind"], response.json())
