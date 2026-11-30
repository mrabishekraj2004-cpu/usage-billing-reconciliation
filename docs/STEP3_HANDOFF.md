# Step 3 interface handoff

The backend contract is in [ARCHITECTURE.md](ARCHITECTURE.md); local commands are in [README.md](../README.md). Step 2 integration is unverified in this sandbox. Payloads below are representative contract outputs, not observed responses.

Use Authorization: Bearer synthetic-importer-token for import, reconciliation, preview, and investigation mutations. Use Authorization: Bearer synthetic-reviewer-token for decisions. All cents are signed integers, import decimals are strings, and timestamps are UTC ISO 8601. The UI must never calculate rates or adjustments.

| UI need | Route | Representative fields |
| --- | --- | --- |
| Load synthetic records | POST /v1/imports | kind and records; result per record has id, disposition, receipt_id; conflicts include item_status 409 and reason. |
| Reconcile invoice | POST /v1/reconciliations for demo_issuer/inv_jul_001 | line_wrong: wrong_rate, rate_new, billed_minor 2500, expected_minor 1875, difference_minor -625, finding_id f_wrong. line_correct: matched, 1500/1500/0, no finding. Totals 4000/3375/-625, blocked_count 0. |
| Show finding and proof | GET /v1/findings/f_wrong; GET /v1/findings/f_wrong/evidence | evidence_digest, source items and digests, occurrence/arrival times, rate intervals, provenance_label confirmed or inferred, calculation trace. |
| Preview credit | POST /v1/findings/f_wrong/proposals with expected_evidence_digest | proposal_id p_wrong, proposal_hash, status proposed, amount_minor -625, issued_minor 4000, net_after_adjustment_minor 3375. |
| Approve/reject | POST /v1/proposals/p_wrong/decisions with decision, request_key, expected_proposal_hash | approved: adjustment_id adj_wrong, amount_minor -625, decision_id. Retry returns same result. Rejected has null adjustment. |
| Draft explanation | POST /v1/findings/f_wrong/investigations with evidence_digest | ranked hypotheses and cited evidence IDs; provider deterministic-substitute. |

Review states: correct line has no finding; blocked_missing_event, blocked_missing_rate, blocked_ambiguous_rate, or blocked_mismatch disables preview; proposed enables authorized decision; approved/rejected are terminal. Display issued invoice total separately from net after adjustment. Label cause inferred when export pricing provenance is missing.

Empty invoice returns 404. Stale evidence/proposal hash, conflicting terminal decision, used request key, or already approved correction scope returns 409 with code/message/details. Malformed input returns 422; missing authentication 401; importer attempting approval 403; optional investigator failure 503. The UI may disable duplicate clicks while a decision is in flight, while the backend enforces idempotency.
