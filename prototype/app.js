const main = document.querySelector("#main-content");
const toast = document.querySelector("#toast");
const connectionDialog = document.querySelector("#connection-dialog");
const connectionForm = document.querySelector("#connection-form");
const connectionButton = document.querySelector("#connection-button");
const connectionStatus = document.querySelector("#api-status");
const rejectDialog = document.querySelector("#reject-dialog");
const screenNames = {
  overview: "Overview",
  invoice: "Reconciliation",
  finding: "Evidence",
  review: "Adjustments",
  decision: "Activity & decisions",
  integrations: "Integrations",
  settings: "Workspace settings",
  team: "Team & access",
  profile: "Profile settings",
};
const loopback = ["localhost", "127.0.0.1"].includes(window.location.hostname);
const defaultApiBase = loopback && window.location.port === "4173"
  ? `${window.location.protocol}//${window.location.hostname}:8000`
  : window.location.origin;

const state = {
  apiBase: defaultApiBase,
  authMode: loopback ? "local" : "oidc",
  authConfig: null,
  token: "",
  session: null,
  connected: false,
  loading: false,
  pending: false,
  screen: "overview",
  signedIn: false,
  demoMode: false,
  authPage: "login",
  authMessage: "",
  demoDecision: null,
  settingsTab: "workspace",
  profile: { name: "Alex Morgan", email: "alex.morgan@example.com", role: "Workspace admin", timezone: "America/New_York" },
  workspace: { name: "Northstar Systems", timezone: "America/New_York", currency: "USD" },
  preferences: { emailAlerts: true, weeklyDigest: false, securityAlerts: true },
  reconciliation: null,
  invoice: null,
  finding: null,
  evidence: null,
  proposal: null,
  investigator: null,
  error: null,
  conflict: null,
  importResults: null,
  replayResult: null,
  lastApproval: null,
};

class ApiError extends Error {
  constructor(status, body) {
    super(body?.message || `API request failed (${status})`);
    this.status = status;
    this.code = body?.code || "request_failed";
    this.details = body?.details || {};
  }
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[char]);
}

function money(minor, currency = "USD") {
  if (minor === null || minor === undefined) return "—";
  const formatted = new Intl.NumberFormat("en-US", { style: "currency", currency }).format(Math.abs(minor) / 100);
  return minor < 0 ? `-${formatted}` : formatted;
}

function announce(message) {
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(announce.timer);
  announce.timer = setTimeout(() => { toast.hidden = true; }, 3600);
}

function setTopbar() {
  const signedIn = state.signedIn || state.connected;
  connectionStatus.innerHTML = state.demoMode && !state.connected
    ? '<span aria-hidden="true"></span> DEMO DATA'
    : state.connected
      ? '<span aria-hidden="true"></span> API CONNECTED'
      : '<span aria-hidden="true"></span> API DISCONNECTED';
  connectionStatus.classList.toggle("demo-status", state.demoMode && !state.connected);
  connectionStatus.classList.toggle("connected", state.connected);
  connectionButton.textContent = state.connected ? "API connection" : "Connect live API";
  connectionButton.hidden = !signedIn;
  document.querySelector("#role-label").textContent = state.demoMode && !state.connected
    ? "Interactive preview"
    : state.connected
      ? state.authMode === "oidc" ? "Authenticated session" : "Local API session"
      : "Not connected";
  document.querySelector("#topbar-current").textContent = screenNames[state.screen] || "Overview";
  document.querySelector("#workspace-name").textContent = state.workspace.name;
  document.querySelector("#topbar-name").textContent = state.profile.name;
  document.querySelector("#topbar-role").textContent = state.profile.role;
  const initials = state.profile.name.split(/\s+/).map((part) => part[0]).slice(0, 2).join("").toUpperCase(); document.querySelector("#topbar-avatar").textContent = initials; document.querySelector("#sidebar-avatar").textContent = initials;
  document.querySelector("#sidebar-profile-name").textContent = state.profile.name;
  document.querySelector("#sidebar-profile-role").textContent = state.profile.role;
}

function renderNav() {
  const signedIn = state.signedIn || state.connected;
  document.querySelectorAll(".nav-item").forEach((button) => {
    const active = button.dataset.screen === state.screen;
    button.classList.toggle("is-current", active);
    button.disabled = !signedIn || state.loading;
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
}

function go(screen) {
  if (!(state.signedIn || state.connected) || !screenNames[screen]) return;
  state.screen = screen;
  document.querySelector("#profile-menu").hidden = true;
  document.querySelector(".app-shell").classList.remove("sidebar-open");
  render();
  window.scrollTo({ top: 0, behavior: "smooth" });
  main.focus({ preventScroll: true });
}
function shell(title, subtitle, kicker, actions = "") {
  return `<div class="main-content"><div class="page-head"><div><p class="eyebrow">${esc(kicker)}</p><h1>${esc(title)}</h1><p>${esc(subtitle)}</p></div><div class="head-actions">${actions}</div></div>`;
}

function errorBanner(error = state.error) {
  if (!error) return "";
  const code = error.code || "network_error";
  const status = error.status ? `${error.status} · ` : "Network error · ";
  let message = error.message || "The API could not be reached. Check the API address and service status.";
  if (code === "unauthorized") message = state.authMode === "oidc"
    ? "The API did not accept this Auth0 access token or its billing claims. Sign in again or contact an administrator."
    : "The bearer token was not accepted. Reconnect with an authorized local token.";
  if (code === "identity_provider_not_configured") message = "Hosted sign-in is not configured. Set the Auth0 issuer, API audience, client ID, and exact HTTPS origin.";
  if (code === "forbidden") message = error.message || "The API denied this action for the signed-in billing role.";
  if (code === "invoice_not_found") message = "The invoice was not found. Load the canonical seed into the API database, then retry.";
  return `<div class="banner error" role="alert"><strong>${esc(status + code)}.</strong> ${esc(message)}</div>`;
}

async function api(path, { method = "GET", body } = {}) {
  const headers = { Authorization: `Bearer ${state.token}` };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(`${state.apiBase}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, { code: "network_error", message: "The API could not be reached. Check that FastAPI is running and that the address is correct." });
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(response.status, payload);
  return payload;
}

async function fetchCanonicalFixture() {
  const response = await fetch("/fixtures/canonical.json", { cache: "no-store" });
  if (!response.ok) throw new ApiError(response.status, { code: "fixture_unavailable", message: "Serve the project root so /fixtures/canonical.json is available." });
  return response.json();
}

function isImporterSession() {
  return state.session?.role === "billing_importer";
}

function wrongLine() {
  return state.invoice?.lines?.find((line) => line.line_pk === "line_wrong") || null;
}

function selectedProposal() {
  const findingId = wrongLine()?.finding_id;
  return state.invoice?.proposals?.find((proposal) => proposal.finding_id === findingId) || state.proposal || null;
}

function selectedAdjustment() {
  const proposal = selectedProposal();
  return state.invoice?.adjustments?.find((adjustment) => adjustment.proposal_id === proposal?.proposal_id) || null;
}

function applySnapshot(snapshot) {
  state.invoice = snapshot;
  state.proposal = selectedProposal();
  state.lastApproval = state.proposal?.status === "approved" ? {
    status: state.proposal.status,
    decision_id: state.proposal.decision_id,
    adjustment_id: selectedAdjustment()?.adjustment_id || null,
    amount_minor: selectedAdjustment()?.amount_minor ?? state.proposal.amount_minor,
  } : null;
}

async function loadInvoice({ quiet = false } = {}) {
  state.loading = true;
  state.error = null;
  render();
  try {
    state.session = await api("/v1/session");
    const reconciliation = await api("/v1/reconciliations", {
      method: "POST",
      body: { issuer: "demo_issuer", invoice_id: "inv_jul_001" },
    });
    const snapshot = await api("/v1/invoices/demo_issuer/inv_jul_001");
    state.reconciliation = reconciliation;
    applySnapshot(snapshot);
    const line = wrongLine();
    state.finding = null;
    state.evidence = null;
    state.investigator = null;
    if (line?.finding_id) {
      const [finding, evidence] = await Promise.all([
        api(`/v1/findings/${encodeURIComponent(line.finding_id)}`),
        api(`/v1/findings/${encodeURIComponent(line.finding_id)}/evidence`),
      ]);
      state.finding = finding;
      state.evidence = evidence;
    }
    state.connected = true;
    state.signedIn = true;
    state.demoMode = false;
    state.loading = false;
    state.error = null;
    render();
    if (!quiet) announce("Invoice and persisted review state loaded from FastAPI.");
    return snapshot;
  } catch (error) {
    state.loading = false;
    state.connected = error.code !== "unauthorized" && Boolean(state.token);
    state.signedIn = state.connected;
    state.error = error;
    render();
    throw error;
  }
}

function startConnection({ signup = false } = {}) {
  if (state.authMode === "oidc") {
    if (!state.authConfig) {
      state.error = new ApiError(503, { code: "identity_provider_not_configured", message: "Hosted sign-in settings are unavailable." });
      render();
      return;
    }
    if (state.connected) {
      window.BillingAuth.logout(state.authConfig);
      return;
    }
    state.error = null;
    const begin = signup ? window.BillingAuth.signup : window.BillingAuth.login;
    begin(state.authConfig).catch((error) => {
      state.error = new ApiError(0, { code: "oidc_login_failed", message: error.message || "Auth0 sign-in could not be started." });
      render();
    });
    return;
  }
  document.querySelector("#api-url").value = state.apiBase;
  document.querySelector("#api-token").value = "";
  connectionDialog.showModal();
  document.querySelector("#api-token").focus();
}

connectionButton.addEventListener("click", () => startConnection());
document.querySelector("#cancel-connection").addEventListener("click", () => connectionDialog.close());
connectionForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  state.apiBase = document.querySelector("#api-url").value.trim().replace(/\/+$/, "");
  state.token = document.querySelector("#api-token").value;
  state.session = null;
  document.querySelector("#api-token").value = "";
  state.screen = "overview";
  state.importResults = null;
  state.replayResult = null;
  connectionDialog.close();
  try {
    await loadInvoice();
  } catch {
    if (state.error?.code === "unauthorized") startConnection();
  }
});

function lineStatus(status) {
  if (status === "wrong_rate") return ["status-wrong", "◆", "Wrong rate"];
  if (status === "matched") return ["status-matched", "✓", "Matched"];
  if (status?.startsWith("blocked_")) return ["status-blocked", "!", status.replaceAll("_", " ")];
  return ["status-pending", "…", status || "Not reconciled"];
}

function invoiceTotals() {
  const totals = state.invoice?.totals;
  if (!totals) return "";
  const currency = state.invoice.currency || "USD";
  const expected = totals.expected_minor === null ? "Blocked" : money(totals.expected_minor, currency);
  const discrepancy = totals.difference_minor === null ? "—" : money(totals.difference_minor, currency);
  return `<section class="metric-grid" aria-label="Invoice totals"><article class="card metric"><div class="metric-label">Issued invoice</div><div class="metric-value">${money(totals.issued_minor, currency)}</div><div class="metric-sub">Immutable source · ${esc(currency)}</div></article><article class="card metric"><div class="metric-label">Expected total</div><div class="metric-value">${expected}</div><div class="metric-sub">Resolved from event occurrence time</div></article><article class="card metric ${totals.difference_minor < 0 ? "alert" : "neutral"}"><div class="metric-label">Expected difference</div><div class="metric-value">${discrepancy}</div><div class="metric-sub">Expected minus issued</div></article></section>`;
}

function invoiceTable() {
  const lines = state.invoice?.lines || [];
  if (!lines.length) return `<section class="card empty-state"><div class="empty-icon" aria-hidden="true">∅</div><h2>No invoice lines</h2><p>The API returned no invoice rows to review.</p></section>`;
  return `<section class="card section-card"><div class="section-heading"><div><h2>Invoice line items</h2><p>Amounts are rendered from the reconciliation response.</p></div><span class="small-count">${lines.length} LINES</span></div><div class="table-wrap"><table aria-label="Invoice line reconciliation"><thead><tr><th>Invoice line</th><th>Usage event</th><th>Billed</th><th>Expected</th><th>Difference</th><th>Status</th><th></th></tr></thead><tbody>${lines.map((line) => {
    const [className, glyph, label] = lineStatus(line.status);
    const isWrong = line.line_pk === "line_wrong";
    const eventId = isWrong ? "evt_late" : "evt_control";
    return `<tr><td data-label="Invoice line"><div><div class="line-title">API calls · ${esc(line.line_pk === "line_wrong" ? "late usage" : "control")}</div><div class="line-sub mono">${esc(line.line_pk)}</div></div></td><td data-label="Usage event"><div><div class="line-title">${isWrong ? "1,250" : "1,000"} units</div><div class="line-sub mono">${eventId}</div></div></td><td data-label="Billed" class="money">${money(line.billed_minor, state.invoice.currency)}</td><td data-label="Expected" class="money">${money(line.expected_minor, state.invoice.currency)}</td><td data-label="Difference" class="money ${line.difference_minor < 0 ? "negative" : ""}">${money(line.difference_minor, state.invoice.currency)}</td><td data-label="Status"><span class="status-pill ${className}"><span class="status-glyph" aria-hidden="true">${glyph}</span>${esc(label)}</span></td><td data-label="Action">${line.finding_id ? `<button class="button-link row-link" data-screen="finding">View evidence →</button>` : `<span class="line-sub">No finding</span>`}</td></tr>`;
  }).join("")}</tbody></table></div></section>`;
}

function invoiceScreen() {
  if (!state.connected && !state.loading) {
    const hosted = state.authMode === "oidc";
    const title = hosted ? "Sign in to billing review" : "Connect to the billing API";
    const subtitle = hosted ? "Use your administrator-assigned Auth0 billing role and account." : "Load the canonical invoice and reviewer state from the local FastAPI service.";
    const message = hosted
      ? "Sign in with Auth0. The API checks the access token, billing role, and account scope on every request."
      : "Connect to FastAPI with an explicit local bearer token. Credentials stay in page memory and clear on reload.";
    const action = hosted ? "Sign in with Auth0" : "Connect and load invoice";
    const localSetup = hosted ? "" : `<section class="card callout" style="margin-top:14px"><span class="callout-kicker">Local setup</span><h3 style="margin-top:8px">Seed PostgreSQL before connecting</h3><p>Apply the migration, load <code>fixtures/canonical.json</code> through <code>scripts.seed</code>, then start FastAPI and this static app.</p></section>`;
    return shell(title, subtitle, "LIVE REVIEW") + `${errorBanner()}<section class="card empty-state"><div class="empty-icon" aria-hidden="true">?</div><h2>${hosted ? "Administrator sign-in required" : "Ready to reconcile"}</h2><p>${message}</p><button class="button button-primary" data-action="connect">${action}</button></section>${localSetup}</div>`;
  }
  if (state.loading) return shell("Loading July usage invoice", "Reading reconciliation and approval state from FastAPI.", "INVOICE RECONCILIATION") + `<section class="card skeleton-card" aria-busy="true"><span class="loading-label">Loading invoice lines and persisted decisions…</span><div class="skeleton large"></div><div class="skeleton"></div><div class="skeleton"></div></section></div>`;
  const lines = state.invoice?.lines || [];
  const findingCount = lines.filter((line) => line.finding_id).length;
  const blockedCount = state.invoice?.totals?.blocked_count || 0;
  const actions = `<button class="button button-quiet" data-action="reload">↻ Refresh from API</button><button class="button button-primary" data-action="replay">${isImporterSession() ? "Replay source records" : "Refresh review state"}</button>`;
  let banner = state.conflict ? `<div class="banner error" role="alert"><strong>${esc(state.conflict.title)}</strong> ${esc(state.conflict.message)}</div>` : errorBanner();
  if (!banner && blockedCount) banner = `<div class="banner error" role="status"><strong>Reconciliation blocked.</strong> ${blockedCount} line(s) do not have a unique expected charge. No price finding is created for blocked lines.</div>`;
  else if (!banner && !findingCount) banner = `<div class="banner success" role="status">All invoice lines matched. There are no findings to review.</div>`;
  else if (!banner) banner = `<div class="banner info"><strong>${findingCount} finding needs review.</strong> The issued invoice remains at its source total while a correction is reviewed separately.</div>`;
  const proposal = selectedProposal();
  const adjustments = state.invoice?.adjustments || [];
  return shell("July usage invoice", "demo_issuer · inv_jul_001 · issued 02 Jul 2026 at 09:00 UTC", "INVOICE RECONCILIATION", actions) + banner + invoiceTotals() + `<div class="invoice-grid">${invoiceTable()}<aside class="side-stack"><section class="card callout"><div class="callout-top"><span class="callout-kicker">Finding summary</span><span class="status-pill ${blockedCount ? "status-blocked" : findingCount ? "status-wrong" : "status-matched"}">${blockedCount ? "Blocked" : findingCount ? `${findingCount} open` : "0 open"}</span></div><h3>${blockedCount ? "Pricing evidence incomplete" : findingCount ? "Retired rate on line_wrong" : "No pricing discrepancy"}</h3><p>${blockedCount ? "A rate could not be resolved for every line. Review is disabled until the source issue is corrected." : findingCount ? "Open the affected line to trace the selected version, source evidence, and signed calculation." : "All lines match their applicable rates; no correction is available."}</p><div class="callout-divider"></div><div class="trace-row"><span>Proposal state</span><strong>${esc(proposal?.status || "none")}</strong></div><div class="trace-row"><span>Separate adjustments</span><strong>${adjustments.length}</strong></div>${findingCount ? `<div class="callout-divider"></div><button class="button-text" data-screen="finding">Inspect source evidence →</button>` : ""}</section><section class="card callout"><span class="callout-kicker">Issued ledger</span><h3 style="margin-top:10px">Invoice preserved</h3><p>The dashboard shows the issued total separately from any approved adjustment and the resulting net.</p></section></aside></div></div>`;
}

function evidenceItem(item) {
  const labels = { line_wrong: "Issued invoice line", evt_late: "Late usage event", rate_old: "Exported rate version", rate_new: "Applicable rate version", acct_demo: "Account pricing plan" };
  return `<div class="evidence-item"><span class="evidence-icon" aria-hidden="true">${item.evidence_id.startsWith("line") ? "L" : item.evidence_id.startsWith("evt") ? "E" : item.evidence_id.startsWith("rate") ? "R" : "A"}</span><div class="evidence-copy"><strong>${esc(item.evidence_id)}</strong><small>${esc(labels[item.evidence_id] || "Pricing evidence")}</small></div><span class="source-chip">${esc((item.payload_digest || "").slice(0, 8))}</span></div>`;
}

function findingScreen() {
  if (!state.connected) return invoiceScreen();
  const line = wrongLine();
  if (!line?.finding_id || !state.finding || !state.evidence) return shell("No finding to inspect", "The API did not return a price finding for this invoice.", "FINDING & EVIDENCE") + `${errorBanner()}<section class="card empty-state"><div class="empty-icon" aria-hidden="true">✓</div><h2>${line?.status?.startsWith("blocked_") ? "Pricing is blocked" : "No findings"}</h2><p>${line?.status?.startsWith("blocked_") ? "A unique rate must resolve before an evidence bundle or proposal can be created." : "The invoice lines matched the pricing catalog."}</p><button class="button button-quiet" data-screen="invoice">Return to invoice</button></section></div>`;
  const items = state.evidence.items || [];
  const event = items.find((item) => item.evidence_id === state.finding.event_pk);
  const selectedRate = items.find((item) => item.evidence_id === state.finding.selected_rate_id);
  const lineEvidence = items.find((item) => item.evidence_id === state.finding.line_pk);
  const exportRate = items.find((item) => item.evidence_id === lineEvidence?.export_rate_id);
  const inferred = state.evidence.provenance_label === "inferred";
  const calc = state.evidence.calculation;
  const proposal = selectedProposal();
  return shell("Why this line differs", `Finding ${state.finding.finding_id} · ${state.finding.rule_code} · evidence bundle from the reconciliation ledger`, "FINDING & EVIDENCE", `<button class="button button-quiet" data-screen="invoice">← Back to invoice</button>`) + `${errorBanner()}${state.conflict ? `<div class="banner error" role="alert"><strong>${esc(state.conflict.title)}</strong> ${esc(state.conflict.message)}</div>` : ""}<div class="detail-grid"><div class="detail-main"><section class="card finding-summary"><div class="callout-top"><span class="status-pill status-wrong"><span aria-hidden="true">◆</span>Wrong rate</span><span class="status-pill ${inferred ? "status-pending" : "status-matched"}">${inferred ? "Inferred cause" : "Confirmed export provenance"}</span></div><h2>Expected charge is ${state.finding.difference_minor < 0 ? "lower by" : "higher by"} ${money(Math.abs(state.finding.difference_minor), state.finding.currency)}</h2><p>Pricing resolves on <code>occurred_at</code> using inclusive-start and exclusive-end intervals. Arrival time records lateness and does not choose the rate.</p><div class="amount-grid"><div class="amount-cell"><span>Issued line · billed</span><strong>${money(state.finding.billed_minor, state.finding.currency)}</strong></div><div class="amount-cell"><span>Expected at ${esc(state.finding.selected_rate_id)}</span><strong>${money(state.finding.expected_minor, state.finding.currency)}</strong></div><div class="amount-cell emphasis"><span>Expected − billed</span><strong>${money(state.finding.difference_minor, state.finding.currency)}</strong></div></div><div class="math-line"><span>${esc(calc.quantity)} units × $${esc(calc.unit_rate)}</span><span>=</span><strong>${money(calc.expected_minor, state.finding.currency)}</strong><span>${esc(calc.rounding)}</span></div></section><section class="card timeline"><h3>Pricing timeline</h3><p class="timeline-intro">The event occurrence time is the rate selector. The later arrival explains when the source was received.</p><div class="rate-track">${exportRate ? `<div class="rate-item"><span class="rate-dot" aria-hidden="true"></span><div class="rate-box"><strong>${esc(exportRate.evidence_id)} · export</strong><div class="rate-price">$${esc(exportRate.unit_rate)} / call</div><small>${esc(exportRate.effective_from)} → ${esc(exportRate.effective_to)} UTC<br>End is exclusive</small></div></div>` : ""}<div class="rate-item selected"><span class="rate-dot" aria-hidden="true"></span><div class="rate-box"><strong>${esc(selectedRate.evidence_id)} · selected</strong><div class="rate-price">$${esc(selectedRate.unit_rate)} / call</div><small>From ${esc(selectedRate.effective_from)} UTC<br>Start is inclusive</small></div></div></div><div class="time-grid"><div class="time-box"><span>EVENT OCCURRED · rate selector</span><strong>${esc(event.occurred_at)}</strong></div><div class="time-box"><span>EVENT ARRIVED · receipt time</span><strong>${esc(event.arrived_at)}</strong></div></div><div class="rule-note">Boundary rule: <code>effective_from ≤ occurred_at &lt; effective_to</code>. ${inferred ? "The export has no rate provenance; the cause statement is an inference from the billed amount and catalog." : "The export rate ID and billed amount support the retired-rate explanation."}</div></section></div><div class="detail-side"><section class="card evidence-card"><h3>Evidence bundle</h3><div class="evidence-list">${items.map(evidenceItem).join("")}</div><div class="callout-divider"></div><div class="trace-row"><span>Bundle digest</span><strong>${esc(state.evidence.evidence_digest)}</strong></div><div class="trace-row"><span>Cause statement</span><strong>${inferred ? "Inferred" : "Confirmed"}</strong></div></section><section class="card investigator-card"><div class="investigator-header"><h3>Investigator draft</h3><span class="ai-tag">${esc(state.investigator?.provider || "API")}</span></div>${state.investigator ? state.investigator.hypotheses.map((hypothesis) => `<p><strong>${esc(hypothesis.cause)} · ${esc(hypothesis.confidence)}</strong><br>${esc(hypothesis.explanation)}</p><div class="citation-list">${hypothesis.supporting_evidence_ids.map((id) => `<span class="citation">${esc(id)}</span>`).join("")}</div>`).join("") : `<p>Rank a likely cause from this finding's evidence. The investigator can suggest explanations, but it cannot change the rate, amount, or approval.</p><button class="button button-quiet button-sm" data-action="investigate" ${state.pending ? "disabled" : ""}>Draft evidence-linked explanation</button>`}</section></div><div class="head-actions" style="margin-top:15px"><button class="button button-primary" data-action="preview" ${state.pending || proposal?.status === "approved" || proposal?.status === "rejected" ? "disabled" : ""}>${proposal ? `Open proposal ${esc(proposal.proposal_id)} →` : "Preview adjustment →"}</button></div></div>`;
}

function reviewScreen() {
  const proposal = selectedProposal();
  if (!proposal) return shell("No proposal to review", "Create a preview from the current finding before recording a decision.", "ADJUSTMENT REVIEW") + `${errorBanner()}<section class="card empty-state"><p>A blocked line or matched line cannot create a proposal.</p><button class="button button-quiet" data-screen="finding">Return to evidence</button></section></div>`;
  const status = proposal.status;
  const isOpen = status === "proposed";
  const pending = state.pending;
  const err403 = state.error?.status === 403;
  const currency = proposal.currency || "USD";
  const totals = state.invoice.totals;
  return shell("Review adjustment", `Correction proposal ${proposal.proposal_id} · finding ${proposal.finding_id}`, "ADJUSTMENT REVIEW", `<button class="button button-quiet" data-screen="finding">← Review evidence</button>`) + `${errorBanner()}${state.conflict ? `<div class="banner error" role="alert"><strong>${esc(state.conflict.title)}</strong> ${esc(state.conflict.message)}</div>` : ""}${pending ? `<div class="banner" role="status" aria-live="polite"><strong>Decision pending.</strong> Waiting for the API to commit the review.</div>` : ""}${err403 ? `<div class="banner error" role="alert"><strong>403 · reviewer role required.</strong> The API denied this decision. Sign in with a reviewer token to continue.</div>` : ""}<div class="review-layout"><section class="card review-breakdown"><div class="callout-top"><span class="status-pill ${status === "approved" ? "status-approved" : status === "rejected" ? "status-rejected" : "status-proposed"}">${esc(status)}</span><span class="mono">${esc(proposal.proposal_id)}</span></div><h2>Credit the overbilled usage</h2><p>Amount and totals come from the stored proposal response. The issued invoice remains unchanged.</p><div class="financial-row"><span>Issued invoice total</span><strong>${money(proposal.issued_minor, currency)}</strong></div><div class="financial-row"><span>Adjustment amount</span><strong class="money negative">${money(proposal.amount_minor, currency)}</strong></div><div class="financial-row net"><span>Net after adjustment</span><strong>${money(proposal.net_after_adjustment_minor, currency)}</strong></div><div class="review-actions">${pending ? `<button class="button button-primary" disabled>Decision pending…</button>` : `<button class="button button-primary" data-action="approve" ${!isOpen ? "disabled" : ""}>Approve adjustment · ${money(proposal.amount_minor, currency)}</button><button class="button button-quiet" data-action="reject" ${!isOpen ? "disabled" : ""}>Reject proposal</button>`}</div><div class="trace-row"><span>Proposal hash</span><strong>${esc(proposal.proposal_hash)}</strong></div></section><aside class="card review-breakdown"><h3>What your decision records</h3><div class="decision-meaning"><div class="meaning-item"><span class="meaning-icon" aria-hidden="true">✓</span><span><strong>Approve</strong> records one decision, a separate adjustment, and an audit entry in the backend transaction.</span></div><div class="meaning-item"><span class="meaning-icon no-adjust" aria-hidden="true">—</span><span><strong>Reject</strong> records a terminal decision and audit entry without creating an adjustment.</span></div><div class="meaning-item"><span class="meaning-icon" aria-hidden="true">↻</span><span><strong>Retry</strong> returns the committed decision for this proposal.</span></div></div><div class="callout-divider"></div><div class="trace-row"><span>Account scope</span><strong>acct_demo</strong></div><div class="trace-row"><span>Correction scope</span><strong>line_wrong:WRONG_RATE</strong></div></aside></div></div>`;
}

function decisionScreen() {
  const proposal = selectedProposal();
  if (!proposal || !["approved", "rejected"].includes(proposal.status)) return shell("Decision and replay", "No terminal decision is recorded for this proposal yet.", "DECISION & REPLAY") + `${errorBanner()}<section class="card empty-state"><div class="empty-icon" aria-hidden="true">…</div><h2>Review is still open</h2><p>Preview the correction and ask an authorized reviewer to approve or reject it.</p><button class="button button-primary" data-screen="review">Open adjustment review</button></section></div>`;
  const approved = proposal.status === "approved";
  const adjustment = selectedAdjustment();
  const totals = state.invoice.totals;
  const currency = state.invoice.currency || "USD";
  return shell("Decision and replay", "Persisted decision state recovered from the invoice API.", "DECISION & REPLAY", `<button class="button button-quiet" data-action="reload">↻ Refresh from API</button>`) + `${errorBanner()}<div class="decision-layout"><section class="card decision-card"><div class="decision-hero"><span class="decision-check" aria-hidden="true">${approved ? "✓" : "—"}</span><div><p class="eyebrow">TERMINAL REVIEW DECISION</p><h2>${approved ? "Correction approved" : "Proposal rejected"}</h2><p>${approved ? "The reviewer decision and adjustment are committed. The invoice itself has not changed." : "The rejection is committed. No adjustment was recorded."}</p></div></div><div class="decision-details"><div class="decision-detail"><span>Decision ID</span><strong>${esc(proposal.decision_id || "Not returned")}</strong></div><div class="decision-detail"><span>Proposal ID</span><strong>${esc(proposal.proposal_id)}</strong></div><div class="decision-detail"><span>Adjustment ID</span><strong>${esc(adjustment?.adjustment_id || "None created")}</strong></div><div class="decision-detail"><span>Signed amount</span><strong class="${approved ? "money negative" : ""}">${approved ? money(adjustment?.amount_minor ?? proposal.amount_minor, currency) : money(0, currency)}</strong></div></div><div class="financial-row"><span>Issued invoice total</span><strong>${money(totals.issued_minor, currency)}</strong></div><div class="financial-row"><span>Net adjustment ledger</span><strong>${money(totals.adjustment_minor, currency)}</strong></div><div class="financial-row net"><span>Net after adjustment</span><strong>${money(totals.net_minor, currency)}</strong></div><div class="banner success" style="margin-top:15px"><strong>Persisted invoice state.</strong> Issued total ${money(totals.issued_minor, currency)} · ${totals.approved_adjustment_count} approved adjustment(s) · net ${money(totals.net_minor, currency)}.</div></section><section class="card replay-panel"><h3>Prove replay safety</h3><p>${isImporterSession() ? "Replay canonical source records and reconciliation; source writes are limited to importers." : "Refresh reconciliation without importing source records, then retry approval with a new request key."}</p><button class="button button-quiet button-sm" data-action="replay" ${state.pending ? "disabled" : ""}>↻ ${isImporterSession() ? "Replay source records + reconciliation" : "Refresh + approval retry"}</button>${approved && !isImporterSession() ? `<button class="button button-primary button-sm" style="width:100%;margin-top:8px" data-action="repeat-approval" ${state.pending ? "disabled" : ""}>Repeat approval with new key</button>` : ""}${state.replayResult ? `<div class="replay-result" role="status"><strong>Replay completed.</strong><br>${esc(state.replayResult.dispositions)}<br>Finding and totals returned unchanged.<br>Retry adjustment: <strong>${esc(state.replayResult.adjustmentId || "not applicable")}</strong><br>Approved adjustment count: <strong>${totals.approved_adjustment_count}</strong>.</div>` : ""}<div class="audit-list"><div class="audit-line"><span>Issued invoice</span><strong>${totals.issued_minor} cents · source row</strong></div><div class="audit-line"><span>Net after adjustment</span><strong>${totals.net_minor} cents</strong></div><div class="audit-line"><span>Approved adjustments</span><strong>${totals.approved_adjustment_count}</strong></div></div></section></div></div>`;
}

function icon(name) {
  const paths = {
    grid: '<rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.5"/>',
    invoice: '<path d="M7 3.5h7l4.5 4.5v12.5a.5.5 0 0 1-.5.5h-11a.5.5 0 0 1-.5-.5v-16a1 1 0 0 1 1-1Z"/><path d="M14 3.5V8h4.5M9 12h6M9 16h6"/>',
    search: '<circle cx="10.8" cy="10.8" r="6.2"/><path d="m15.5 15.5 4.2 4.2"/>',
    adjustment: '<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/>',
    activity: '<path d="M3 12h4l2.2-6 4.2 12 2.2-6H21"/>',
    plug: '<path d="M9 7V3M15 7V3M7 7h10v4a5 5 0 0 1-5 5v5M5 7h14"/>',
    users: '<path d="M16 20v-1.5a3.5 3.5 0 0 0-3.5-3.5h-5A3.5 3.5 0 0 0 4 18.5V20"/><circle cx="10" cy="7.5" r="3.5"/><path d="M17 4.3a3.5 3.5 0 0 1 0 6.7M20 20v-1.5a3.5 3.5 0 0 0-2.5-3.35"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="m19.4 15 .1.1 1.2 1-1.2 2.1-1.5-.5a7.8 7.8 0 0 1-1.7 1l-.3 1.6h-2.4l-.3-1.6a7.8 7.8 0 0 1-1.7-1l-1.5.5-1.2-2.1 1.2-1a7.3 7.3 0 0 1 0-2l-1.2-1 1.2-2.1 1.5.5a7.8 7.8 0 0 1 1.7-1l.3-1.6h2.4l.3 1.6a7.8 7.8 0 0 1 1.7 1l1.5-.5 1.2 2.1-1.2 1a7.3 7.3 0 0 1-.1 1.9Z"/>',
  };
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || paths.grid}</svg>`;
}

function paintIcons() {
  document.querySelectorAll("[data-icon]").forEach((element) => {
    element.innerHTML = icon(element.dataset.icon);
  });
}

function authScreen() {
  const registering = state.authPage === "register";
  const hosted = state.authMode === "oidc" && Boolean(state.authConfig);
  const authNotice = state.authMessage ? `<div class="auth-alert" role="status">${esc(state.authMessage)}</div>` : state.error?.code !== "identity_provider_not_configured" && state.error ? errorBanner() : "";
  const form = hosted
    ? `<div class="provider-auth"><p>Use your organization’s secure sign-in. Ledgerline checks your assigned billing role and account scope.</p><button class="button button-primary button-wide" type="button" data-action="${registering ? "live-signup" : "live-login"}">${registering ? "Create account with SSO" : "Continue with SSO"}</button></div>`
    : `<form class="auth-form" id="auth-demo-form" data-mode="${registering ? "register" : "login"}">
        ${registering ? `<label class="form-field">Full name<input name="name" id="auth-name" type="text" placeholder="Jordan Lee" autocomplete="name" required></label><label class="form-field">Workspace name<input name="workspace" id="auth-workspace" type="text" placeholder="Acme Finance" autocomplete="organization" required></label>` : ""}
        <label class="form-field">Work email<input name="email" id="auth-email" type="email" placeholder="you@company.com" autocomplete="email" required></label>
        <label class="form-field">Password<input name="password" id="auth-password" type="password" placeholder="At least 8 characters" autocomplete="${registering ? "new-password" : "current-password"}" minlength="8" required></label>
        ${registering ? `<label class="form-field">Confirm password<input name="password-confirm" id="auth-password-confirm" type="password" placeholder="Re-enter your password" autocomplete="new-password" minlength="8" required></label>` : `<div class="auth-inline"><label class="check-label"><input type="checkbox" name="remember"> <span>Keep me signed in</span></label><button class="text-button" type="button" data-action="forgot-password">Forgot password?</button></div>`}
        <button class="button button-primary button-wide" type="submit">${registering ? "Create preview profile" : "Sign in to preview"}</button>
        <p class="auth-disclaimer">Preview only. No password is sent, stored, or used to create a real account.</p>
      </form>`;
  return `<div class="auth-page">
    <section class="auth-showcase" aria-label="Ledgerline product preview">
      <a class="auth-brand" href="#" aria-label="Ledgerline"><span class="brand-copy"><strong class="wordmark"><span>ledger</span><span class="wordmark-line">line</span></strong><small>Usage billing, made clear</small></span></a>
      <div class="auth-story-copy"><p class="eyebrow">BILLING OPERATIONS, IN CONTROL</p><h1>Every charge has a story.</h1><p>Trace an invoice difference back to the event, rate, and decision behind it.</p></div>
      <div class="auth-preview-card">
        <div class="auth-preview-head"><span><i></i> JULY RECONCILIATION</span><span>DEMO</span></div>
        <div class="auth-preview-total"><div><small>Issued invoice</small><strong>$40.00</strong></div><span class="preview-arrow">→</span><div><small>Projected after review</small><strong>$33.75</strong></div></div>
        <div class="preview-chart" aria-label="Sample usage trend"><span style="--height:38%"></span><span style="--height:52%"></span><span style="--height:45%"></span><span style="--height:72%"></span><span style="--height:60%"></span><span style="--height:86%"></span><span style="--height:68%"></span><span style="--height:100%"></span><span style="--height:79%"></span><span style="--height:92%"></span><span style="--height:70%"></span><span style="--height:88%"></span></div>
        <div class="auth-preview-foot"><span><i class="status-dot status-amber"></i> 1 finding needs review</span><strong>−$6.25</strong></div>
      </div>
      <p class="auth-showcase-foot"><span>PRIVATE PREVIEW</span><span>·</span><span>SYNTHETIC DATA</span></p>
    </section>
    <section class="auth-panel">
      <div class="auth-card">
        <div class="auth-mobile-brand"><strong class="wordmark"><span>ledger</span><span class="wordmark-line">line</span></strong></div>
        <p class="eyebrow">${registering ? "GET STARTED" : "WELCOME BACK"}</p>
        <h2>${registering ? "Create your workspace" : "Sign in to Ledgerline"}</h2>
        <p class="auth-intro">${registering ? "Set up a preview profile and explore the billing workspace." : "Continue to your billing operations workspace."}</p>
        <div class="auth-tabs" role="tablist" aria-label="Account access">
          <button type="button" role="tab" aria-selected="${!registering}" class="${registering ? "" : "is-active"}" data-auth-page="login">Sign in</button>
          <button type="button" role="tab" aria-selected="${registering}" class="${registering ? "is-active" : ""}" data-auth-page="register">Create account</button>
        </div>
        ${authNotice}
        ${form}
        <div class="auth-divider"><span>OR</span></div>
        <button class="button button-secondary button-wide" type="button" data-action="enter-demo">Explore the sample workspace</button>
        <p class="auth-legal">By continuing, you’re entering an interactive product preview. Demo actions do not change billing records.</p>
      </div>
      <p class="auth-panel-foot">© 2026 Ledgerline · <button type="button" class="text-button" data-action="help-auth">Need help?</button></p>
    </section>
  </div>`;
}

function demoBanner() {
  return state.demoMode && !state.connected
    ? `<div class="demo-banner"><span class="demo-banner-mark">i</span><span><strong>Interactive preview</strong> · Synthetic data only. Decisions and settings stay in this browser session.</span><button type="button" class="text-button" data-screen="integrations">Connect live API</button></div>`
    : "";
}

function overviewScreen() {
  const demo = state.demoMode && !state.connected;
  const totals = state.invoice?.totals;
  const issued = demo || !totals ? 4000 : totals.issued_minor;
  const delta = demo || !totals ? -625 : (totals.difference_minor ?? 0);
  const projected = demo || !totals ? 3375 : totals.expected_minor;
  const openFindings = demo || !state.invoice ? 1 : state.invoice.lines.filter((line) => line.finding_id).length;
  const reviewLabel = state.demoDecision === "approved" ? "Approved in preview" : state.demoDecision === "rejected" ? "Rejected in preview" : "Needs review";
  const actions = `<button class="button button-quiet" data-screen="integrations">${demo ? "Connect live API" : "API settings"}</button><button class="button button-primary" data-screen="invoice">Open reconciliation</button>`;
  return shell(`Good morning, ${esc(state.profile.name.split(" ")[0])}`, "Here’s your billing review at a glance.", "MONDAY · JULY 6, 2026", actions) + demoBanner() + `
    <div class="dashboard-toolbar"><div><span class="toolbar-label">OVERVIEW</span><span class="toolbar-divider">/</span><span>July 2026</span></div><button class="date-filter" type="button" data-action="period-info">${icon("activity")} Last 30 days <span aria-hidden="true">⌄</span></button></div>
    <section class="metric-grid metric-grid-four" aria-label="Billing overview">
      <article class="card metric-card"><div class="metric-card-top"><span class="metric-label">Issued this period</span><span class="metric-icon metric-icon-green">${icon("invoice")}</span></div><div class="metric-value">${money(issued)}</div><div class="metric-foot"><span class="metric-trend trend-neutral">2 invoice lines</span><span class="metric-caption">July usage invoice</span></div></article>
      <article class="card metric-card"><div class="metric-card-top"><span class="metric-label">Potential credit</span><span class="metric-icon metric-icon-amber">${icon("adjustment")}</span></div><div class="metric-value metric-negative">${money(delta)}</div><div class="metric-foot"><span class="status-pill status-wrong">${esc(reviewLabel)}</span><span class="metric-caption">1 open finding</span></div></article>
      <article class="card metric-card"><div class="metric-card-top"><span class="metric-label">Projected net</span><span class="metric-icon metric-icon-blue">${icon("activity")}</span></div><div class="metric-value">${money(projected)}</div><div class="metric-foot"><span class="metric-trend trend-positive">If approved</span><span class="metric-caption">Invoice stays unchanged</span></div></article>
      <article class="card metric-card"><div class="metric-card-top"><span class="metric-label">Reconciliation health</span><span class="metric-icon metric-icon-violet">${icon("search")}</span></div><div class="metric-value">${openFindings ? "1 review" : "Clear"}</div><div class="metric-foot"><span class="metric-trend trend-positive">2 of 2 lines checked</span><span class="metric-caption">Evidence attached</span></div></article>
    </section>
    <div class="dashboard-grid">
      <section class="card chart-card"><div class="section-heading"><div><p class="eyebrow">USAGE ACTIVITY</p><h2>Reconciliation volume</h2><p>Sample daily invoice activity for the current period.</p></div><span class="chart-total">12 <small>events</small></span></div><div class="chart-plot" role="img" aria-label="Sample activity trend over 12 days"><div class="chart-y-labels"><span>12</span><span>8</span><span>4</span><span>0</span></div><div class="chart-area"><div class="chart-grid-lines"><i></i><i></i><i></i><i></i></div><div class="chart-bars">${[32, 48, 41, 69, 54, 82, 61, 96, 74, 86, 63, 80].map((height, index) => `<div class="chart-bar-wrap"><span class="chart-bar ${index === 7 ? "chart-bar-highlight" : ""}" style="--bar-height:${height}%"></span><small>${["Jun 25", "Jun 26", "Jun 27", "Jun 28", "Jun 29", "Jun 30", "Jul 1", "Jul 2", "Jul 3", "Jul 4", "Jul 5", "Jul 6"][index]}</small></div>`).join("")}</div></div></div><div class="chart-legend"><span><i class="legend-dot"></i> Reconciled events</span><span><i class="legend-dot legend-dot-muted"></i> Sample trend</span></div></section>
      <section class="card review-queue-card"><div class="section-heading"><div><p class="eyebrow">REVIEW QUEUE</p><h2>Needs your attention</h2></div><span class="queue-count">${openFindings}</span></div><button class="queue-item" type="button" data-screen="review"><span class="queue-symbol">!</span><span class="queue-copy"><strong>Retired rate on line_wrong</strong><small>July usage invoice · 1 finding</small><span class="queue-meta">Updated Jul 6 · Review required</span></span><span class="queue-amount">−$6.25</span></button><div class="queue-card-footer"><span>One decision keeps the issued invoice intact.</span><button class="button-link" type="button" data-screen="review">Review proposal</button></div></section>
    </div>
    <section class="card activity-card"><div class="section-heading"><div><p class="eyebrow">RECENT ACTIVITY</p><h2>Latest in your workspace</h2></div><button class="button-link" type="button" data-screen="decision">View activity</button></div><div class="activity-list"><div class="activity-row"><span class="activity-icon activity-icon-green">${icon("invoice")}</span><span class="activity-copy"><strong>July usage invoice reconciled</strong><small>2 lines checked against account pricing</small></span><span class="activity-time">Today, 9:00 AM</span></div><div class="activity-row"><span class="activity-icon activity-icon-amber">${icon("search")}</span><span class="activity-copy"><strong>Price finding created</strong><small>line_wrong · occurrence time selected rate_new</small></span><span class="activity-time">Today, 9:01 AM</span></div><div class="activity-row"><span class="activity-icon activity-icon-blue">${icon("adjustment")}</span><span class="activity-copy"><strong>Adjustment proposal ready</strong><small>−$6.25 · reviewer approval required</small></span><span class="activity-time">Today, 9:02 AM</span></div></div></section>`;
}

function demoInvoiceScreen() {
  return shell("July usage invoice", "Review the source invoice and the rates used to reconcile each line.", "RECONCILIATION", `<button class="button button-quiet" data-screen="finding">View evidence</button><button class="button button-primary" data-screen="review">Review adjustment</button>`) + demoBanner() + `
    <section class="invoice-summary card"><div><span class="eyebrow">SOURCE INVOICE</span><h2>July API usage</h2><p><span class="mono">demo_issuer / inv_jul_001</span> · Issued July 2, 2026 at 9:00 AM UTC</p></div><div class="invoice-summary-total"><small>Issued total</small><strong>$40.00</strong><span class="status-pill status-proposed">1 finding</span></div></section>
    <section class="metric-grid metric-grid-three" aria-label="Invoice totals"><article class="card metric-card"><span class="metric-label">Issued total</span><div class="metric-value">$40.00</div><div class="metric-caption">Immutable source invoice</div></article><article class="card metric-card"><span class="metric-label">Expected total</span><div class="metric-value">$33.75</div><div class="metric-caption">Resolved by usage occurrence time</div></article><article class="card metric-card"><span class="metric-label">Difference</span><div class="metric-value metric-negative">−$6.25</div><div class="metric-caption">Potential adjustment · pending review</div></article></section>
    <div class="dashboard-grid invoice-dashboard-grid"><section class="card section-card"><div class="section-heading"><div><p class="eyebrow">LINE ITEMS</p><h2>Reconciled usage</h2><p>Each line is compared with the account’s applicable price version.</p></div><span class="small-count">2 LINES</span></div><div class="table-wrap"><table class="data-table" aria-label="Invoice line reconciliation"><thead><tr><th>Invoice line</th><th>Usage</th><th>Billed</th><th>Expected</th><th>Difference</th><th>Status</th></tr></thead><tbody><tr><td><strong>API calls · control</strong><small class="table-sub">line_correct</small></td><td>1,000 units</td><td>$15.00</td><td>$15.00</td><td>$0.00</td><td><span class="status-pill status-matched">Matched</span></td></tr><tr class="row-attention"><td><strong>API calls · late usage</strong><small class="table-sub">line_wrong</small></td><td>1,250 units</td><td>$25.00</td><td>$18.75</td><td class="metric-negative">−$6.25</td><td><button class="status-pill status-wrong" type="button" data-screen="finding">Review finding</button></td></tr></tbody></table></div></section><aside class="card insight-card"><p class="eyebrow">FINDING SUMMARY</p><span class="status-pill status-wrong">1 open</span><h3>Retired rate applied</h3><p>The event occurred after the new price took effect. The event arrived late, but arrival time does not select the rate.</p><div class="insight-divider"></div><div class="detail-pair"><span>Proposal</span><strong>${state.demoDecision ? `${state.demoDecision} · simulated` : "Awaiting reviewer"}</strong></div><div class="detail-pair"><span>Credit amount</span><strong class="metric-negative">−$6.25</strong></div><button class="button button-secondary button-wide" type="button" data-screen="finding">Inspect evidence</button></aside></div>`;
}

function demoFindingScreen() {
  return shell("Evidence for line_wrong", "Trace the difference from the billed rate to the applicable account price.", "FINDING & EVIDENCE", `<button class="button button-quiet" data-screen="invoice">Back to invoice</button><button class="button button-primary" data-screen="review">Review proposal</button>`) + demoBanner() + `
    <div class="detail-grid"><div class="detail-main"><section class="card finding-summary"><div class="finding-summary-head"><div><p class="eyebrow">PRICE FINDING · WRONG RATE</p><h2>API calls · late usage</h2><p>1,250 units were billed at the retired rate. The occurrence timestamp selects the active rate.</p></div><span class="status-pill status-wrong">−$6.25</span></div><div class="amount-grid"><div class="amount-cell"><span>Issued charge</span><strong>$25.00</strong></div><div class="amount-cell"><span>Expected charge</span><strong>$18.75</strong></div><div class="amount-cell emphasis"><span>Difference</span><strong>−$6.25</strong></div></div><div class="math-line"><span>1,250 units × $0.020</span><span>→</span><strong>1,250 units × $0.015</strong></div></section><section class="card timeline"><div class="section-heading"><div><p class="eyebrow">RATE HISTORY</p><h3>Which version applies?</h3></div><span class="status-pill status-matched">Occurrence-time rule</span></div><p class="timeline-intro">The source event occurred after the new rate took effect. Its later arrival explains the delay; it does not change the pricing date.</p><div class="rate-track"><div class="rate-item"><span class="rate-dot"></span><div class="rate-box"><strong>rate_old</strong><span class="rate-price">$0.020 / unit</span><small>Ended Jul 1, 2026 · 00:00 UTC</small></div></div><div class="rate-item selected"><span class="rate-dot"></span><div class="rate-box"><strong>rate_new</strong><span class="rate-price">$0.015 / unit</span><small>Effective Jul 1, 2026 · 00:00 UTC</small></div></div></div><div class="time-grid"><div class="time-box"><span>Event occurrence</span><strong>Jul 1, 2026 · 00:05 UTC</strong></div><div class="time-box"><span>Event arrival</span><strong>Jul 3, 2026 · 12:00 UTC</strong></div></div><div class="rule-note">The event is matched to the rate effective when usage occurred, not when the event arrived.</div></section></div><aside class="detail-side"><section class="card evidence-card"><p class="eyebrow">SOURCE RECORDS</p><h3>Evidence bundle</h3><div class="evidence-list"><div class="evidence-item"><span class="evidence-icon">L</span><span class="evidence-copy"><strong>line_wrong</strong><small>Issued invoice line</small></span><span class="source-chip">a81d3c0e</span></div><div class="evidence-item"><span class="evidence-icon">E</span><span class="evidence-copy"><strong>evt_late</strong><small>Late usage event</small></span><span class="source-chip">b4e9a76c</span></div><div class="evidence-item"><span class="evidence-icon">R</span><span class="evidence-copy"><strong>rate_new</strong><small>Applicable rate version</small></span><span class="source-chip">d01f67aa</span></div><div class="evidence-item"><span class="evidence-icon">A</span><span class="evidence-copy"><strong>acct_demo</strong><small>Account pricing plan</small></span><span class="source-chip">c937d012</span></div></div></section><section class="card investigator-card"><div class="investigator-header"><h3>Investigation summary</h3><span class="ai-tag">DETERMINISTIC</span></div><p>Occurrence time falls inside <strong>rate_new</strong>. The invoice used the prior rate, producing a $6.25 overcharge. The matched control line remains unchanged.</p><div class="citation-list"><span class="citation">evt_late</span><span class="citation">rate_new</span><span class="citation">line_wrong</span></div></section></aside></div>`;
}

function demoReviewScreen() {
  const status = state.demoDecision ? `${state.demoDecision} · preview only` : "Awaiting review";
  return shell("Review adjustment", "Confirm the proposed credit before it is recorded.", "ADJUSTMENT REVIEW", `<button class="button button-quiet" data-screen="finding">Review evidence</button>`) + demoBanner() + `
    <div class="review-layout"><section class="card review-breakdown"><div class="callout-top"><span class="status-pill ${state.demoDecision === "approved" ? "status-approved" : state.demoDecision === "rejected" ? "status-rejected" : "status-proposed"}">${esc(status)}</span><span class="mono">prop_demo_wrong</span></div><h2>Credit the overbilled usage</h2><p>This proposal is based on the $0.015 rate effective at the event’s occurrence time.</p><div class="financial-row"><span>Issued invoice total</span><strong>$40.00</strong></div><div class="financial-row"><span>Proposed adjustment</span><strong class="money negative">−$6.25</strong></div><div class="financial-row net"><span>Projected net if approved</span><strong>$33.75</strong></div><div class="review-actions"><button class="button button-primary" type="button" data-action="demo-approve" ${state.demoDecision ? "disabled" : ""}>${state.demoDecision === "approved" ? "Approved in preview" : "Simulate approval · −$6.25"}</button><button class="button button-quiet" type="button" data-action="demo-reject" ${state.demoDecision ? "disabled" : ""}>${state.demoDecision === "rejected" ? "Rejected in preview" : "Simulate rejection"}</button></div><p class="simulated-note"><strong>Preview action only.</strong> Nothing is sent to the billing API or written to a database.</p></section><aside class="card review-breakdown"><p class="eyebrow">DECISION CONTROLS</p><h3>What a reviewer confirms</h3><div class="decision-meaning"><div class="meaning-item"><span class="meaning-icon">✓</span><span><strong>Approve</strong> records a separate adjustment; the issued invoice remains unchanged.</span></div><div class="meaning-item"><span class="meaning-icon no-adjust">—</span><span><strong>Reject</strong> records a terminal review decision without a credit.</span></div><div class="meaning-item"><span class="meaning-icon">↗</span><span><strong>Audit trail</strong> links the decision to the proposal and source evidence.</span></div></div><div class="callout-divider"></div><div class="detail-pair"><span>Account scope</span><strong>acct_demo</strong></div><div class="detail-pair"><span>Correction scope</span><strong>line_wrong</strong></div></aside></div>`;
}

function demoDecisionScreen() {
  if (!state.demoDecision) return shell("Activity & decisions", "Review the latest changes and outstanding approvals.", "AUDIT ACTIVITY") + demoBanner() + `<section class="card empty-state"><div class="empty-icon">!</div><h2>One decision is waiting</h2><p>The $6.25 adjustment proposal for <strong>line_wrong</strong> is ready for an authorized reviewer.</p><button class="button button-primary" data-screen="review">Open review</button></section><section class="card activity-card"><div class="section-heading"><div><p class="eyebrow">RECENT ACTIVITY</p><h2>Workspace timeline</h2></div><span class="small-count">JUL 6</span></div><div class="activity-list"><div class="activity-row"><span class="activity-icon activity-icon-green">${icon("invoice")}</span><span class="activity-copy"><strong>Invoice reconciled</strong><small>inv_jul_001 · 2 lines checked</small></span><span class="activity-time">9:00 AM</span></div><div class="activity-row"><span class="activity-icon activity-icon-amber">${icon("search")}</span><span class="activity-copy"><strong>Price finding created</strong><small>line_wrong · rate_new selected by occurrence time</small></span><span class="activity-time">9:01 AM</span></div><div class="activity-row"><span class="activity-icon activity-icon-blue">${icon("adjustment")}</span><span class="activity-copy"><strong>Adjustment proposal ready</strong><small>prop_demo_wrong · $6.25 credit</small></span><span class="activity-time">9:02 AM</span></div></div></section>`;
  return shell("Activity & decisions", "Your preview decision is visible for this session only.", "AUDIT ACTIVITY", `<button class="button button-quiet" data-action="demo-replay">Replay preview</button>`) + demoBanner() + `<section class="card decision-card"><div class="decision-hero"><span class="decision-check">${state.demoDecision === "approved" ? "✓" : "—"}</span><div><p class="eyebrow">SIMULATED DECISION</p><h2>${state.demoDecision === "approved" ? "Adjustment approved in preview" : "Proposal rejected in preview"}</h2><p>This state is temporary and has not been sent to the billing API.</p></div></div><div class="decision-details"><div class="decision-detail"><span>Proposal</span><strong>prop_demo_wrong</strong></div><div class="decision-detail"><span>Source line</span><strong>line_wrong</strong></div><div class="decision-detail"><span>Adjustment</span><strong>${state.demoDecision === "approved" ? "−$6.25 · simulated" : "None"}</strong></div><div class="decision-detail"><span>Issued invoice</span><strong>$40.00 · unchanged</strong></div></div><div class="financial-row net"><span>Projected net</span><strong>${state.demoDecision === "approved" ? "$33.75" : "$40.00"}</strong></div></section><section class="card replay-panel"><h3>Preview replay</h3><p>Replay updates the preview timeline only. It cannot import source records or create an adjustment.</p><button class="button button-secondary" type="button" data-action="demo-replay">Replay demo state</button></section>`;
}

function integrationsScreen() {
  const connected = state.connected;
  return shell("Integrations", "Connect the live billing API when you’re ready to replace preview data.", "CONNECTIONS", `<button class="button button-primary" data-action="connect">${connected ? "Refresh API session" : "Connect live API"}</button>`) + demoBanner() + `<div class="settings-layout"><section class="card settings-card"><p class="eyebrow">BILLING DATA</p><div class="integration-row"><span class="integration-icon integration-icon-green">${icon("activity")}</span><div class="integration-copy"><h2>Billing API</h2><p>Reconciliation, invoice snapshots, evidence, and reviewer decisions.</p></div><span class="connection-pill ${connected ? "is-connected" : ""}"><i></i>${connected ? "Connected" : "Not connected"}</span></div><div class="integration-details"><div><span>Base URL</span><strong>${esc(state.apiBase)}</strong></div><div><span>Authentication</span><strong>${state.authMode === "oidc" ? "Auth0 OIDC" : "Local bearer token"}</strong></div><div><span>Data source</span><strong>${connected ? "FastAPI · PostgreSQL" : "Synthetic preview"}</strong></div></div></section><section class="card settings-card"><p class="eyebrow">IDENTITY</p><div class="integration-row"><span class="integration-icon integration-icon-violet">${icon("users")}</span><div class="integration-copy"><h2>Sign-in provider</h2><p>Use administrator-assigned roles and account claims for secure access.</p></div><span class="connection-pill ${state.authConfig ? "is-connected" : ""}"><i></i>${state.authConfig ? "Configured" : "Preview only"}</span></div><p class="settings-note">Hosted authentication requires Auth0 settings on the API. The local preview never stores account credentials.</p></section><section class="settings-callout"><span class="callout-icon">i</span><div><strong>Preview data is isolated</strong><p>Connecting the API replaces sample data with the state returned by FastAPI. Demo approvals never reach the API.</p></div></section></div>`;
}

function teamScreen() {
  return shell("Team & access", "Manage the people who can review billing changes.", "ADMINISTRATION", `<button class="button button-primary" data-action="invite-member">Invite teammate</button>`) + demoBanner() + `<section class="card section-card"><div class="section-heading"><div><p class="eyebrow">WORKSPACE MEMBERS</p><h2>People with access</h2><p>Preview-only team data. Invitations are not sent.</p></div><span class="small-count">3 MEMBERS</span></div><div class="table-wrap"><table class="data-table"><thead><tr><th>Member</th><th>Role</th><th>Last active</th><th>Status</th></tr></thead><tbody><tr><td><div class="member-cell"><span class="member-avatar member-avatar-green">AM</span><span><strong>Alex Morgan</strong><small>alex.morgan@example.com</small></span></div></td><td>Workspace admin</td><td>Today, 9:02 AM</td><td><span class="status-pill status-matched">Active</span></td></tr><tr><td><div class="member-cell"><span class="member-avatar member-avatar-blue">JT</span><span><strong>Jamie Taylor</strong><small>jamie.taylor@example.com</small></span></div></td><td>Reviewer</td><td>Yesterday</td><td><span class="status-pill status-matched">Active</span></td></tr><tr><td><div class="member-cell"><span class="member-avatar member-avatar-amber">RK</span><span><strong>Riley Kim</strong><small>riley.kim@example.com</small></span></div></td><td>Importer</td><td>Jul 3, 2026</td><td><span class="status-pill status-proposed">Invited</span></td></tr></tbody></table></div></section><section class="permission-grid"><article class="card permission-card"><span class="role-chip role-admin">ADMIN</span><h3>Workspace admin</h3><p>Manage members, integrations, and workspace settings.</p></article><article class="card permission-card"><span class="role-chip role-reviewer">REVIEWER</span><h3>Reviewer</h3><p>Inspect evidence and approve or reject correction proposals.</p></article><article class="card permission-card"><span class="role-chip role-importer">IMPORTER</span><h3>Importer</h3><p>Submit usage records and reconcile invoices. Cannot approve proposals.</p></article></section>`;
}

function settingsScreen() {
  const tabs = [{ id: "workspace", label: "Workspace" }, { id: "notifications", label: "Notifications" }, { id: "security", label: "Security" }];
  let content = "";
  if (state.settingsTab === "notifications") {
    content = `<form id="settings-form" class="settings-card card"><div class="settings-section-head"><div><p class="eyebrow">NOTIFICATIONS</p><h2>Choose what reaches your inbox</h2><p>Preferences are saved in this preview session only.</p></div></div><label class="toggle-row"><span><strong>Review requests</strong><small>Get notified when a proposal needs approval.</small></span><input type="checkbox" name="emailAlerts" ${state.preferences.emailAlerts ? "checked" : ""}></label><label class="toggle-row"><span><strong>Weekly activity digest</strong><small>A summary of reconciliation volume and outcomes.</small></span><input type="checkbox" name="weeklyDigest" ${state.preferences.weeklyDigest ? "checked" : ""}></label><label class="toggle-row"><span><strong>Security alerts</strong><small>Sign-in and workspace access changes.</small></span><input type="checkbox" name="securityAlerts" ${state.preferences.securityAlerts ? "checked" : ""}></label><div class="settings-actions"><span class="simulated-note">Preview preference only</span><button class="button button-primary" type="submit">Save preferences</button></div></form>`;
  } else if (state.settingsTab === "security") {
    content = `<section class="settings-card card"><div class="settings-section-head"><div><p class="eyebrow">SECURITY</p><h2>Authentication & access</h2><p>Review the controls used for billing data.</p></div></div><div class="security-row"><span class="security-icon">✓</span><div><strong>Role-based approvals</strong><small>Only reviewer and administrator roles can approve proposals.</small></div><span class="security-state">Enabled</span></div><div class="security-row"><span class="security-icon">✓</span><div><strong>Account-scoped pricing</strong><small>Rate versions stay within their account boundary.</small></div><span class="security-state">Enabled</span></div><div class="security-row"><span class="security-icon">i</span><div><strong>Preview sign-in</strong><small>${state.demoMode ? "Demo access is active in this browser session." : "Connect the live API to use configured authentication."}</small></div><span class="connection-pill">${state.demoMode ? "Preview" : "Disconnected"}</span></div></section>`;
  } else {
    content = `<form id="settings-form" class="settings-card card"><div class="settings-section-head"><div><p class="eyebrow">WORKSPACE DETAILS</p><h2>Workspace settings</h2><p>Set the defaults used across billing operations.</p></div><span class="preview-only-tag">LOCAL PREVIEW</span></div><label class="form-field">Workspace name<input name="workspaceName" value="${esc(state.workspace.name)}" autocomplete="organization" required></label><div class="form-grid"><label class="form-field">Time zone<select name="timezone"><option value="America/New_York" ${state.workspace.timezone === "America/New_York" ? "selected" : ""}>Eastern Time · New York</option><option value="UTC" ${state.workspace.timezone === "UTC" ? "selected" : ""}>Coordinated Universal Time</option><option value="Asia/Colombo" ${state.workspace.timezone === "Asia/Colombo" ? "selected" : ""}>Sri Lanka Time · Colombo</option></select></label><label class="form-field">Reporting currency<select name="currency"><option value="USD" ${state.workspace.currency === "USD" ? "selected" : ""}>USD · US Dollar</option><option value="EUR" ${state.workspace.currency === "EUR" ? "selected" : ""}>EUR · Euro</option><option value="GBP" ${state.workspace.currency === "GBP" ? "selected" : ""}>GBP · Pound Sterling</option></select></label></div><div class="settings-actions"><span class="simulated-note">Changes stay in this tab</span><button class="button button-primary" type="submit">Save changes</button></div></form>`;
  }
  return shell("Workspace settings", "Configure your workspace, notifications, and security preferences.", "ADMINISTRATION") + demoBanner() + `<div class="settings-tabs" role="tablist" aria-label="Workspace settings">${tabs.map((tab) => `<button type="button" role="tab" aria-selected="${state.settingsTab === tab.id}" class="${state.settingsTab === tab.id ? "is-active" : ""}" data-settings-tab="${tab.id}">${tab.label}</button>`).join("")}<button type="button" class="settings-link" data-screen="team">Team & access ↗</button></div>${content}`;
}

function profileScreen() {
  return shell("Profile settings", "Manage your profile and personal preferences.", "YOUR ACCOUNT") + demoBanner() + `<div class="profile-layout"><section class="card profile-summary"><div class="profile-avatar-large">${esc(state.profile.name.split(/\s+/).map((part) => part[0]).slice(0, 2).join("").toUpperCase())}</div><h2>${esc(state.profile.name)}</h2><p>${esc(state.profile.email)}</p><span class="role-chip role-admin">${esc(state.profile.role.toUpperCase())}</span><div class="profile-summary-foot"><span class="online-dot"></span>${state.demoMode ? "Preview profile · session only" : state.connected ? "Connected account" : "Local account"}</div></section><form id="profile-form" class="settings-card card"><div class="settings-section-head"><div><p class="eyebrow">PERSONAL INFORMATION</p><h2>Profile details</h2><p>Update how your name appears in the workspace.</p></div><span class="preview-only-tag">LOCAL PREVIEW</span></div><label class="form-field">Full name<input name="name" value="${esc(state.profile.name)}" autocomplete="name" required></label><label class="form-field">Work email<input name="email" type="email" value="${esc(state.profile.email)}" autocomplete="email" required></label><div class="form-grid"><label class="form-field">Role<input value="${esc(state.profile.role)}" readonly></label><label class="form-field">Time zone<select name="timezone"><option value="America/New_York" ${state.profile.timezone === "America/New_York" ? "selected" : ""}>Eastern Time &middot; New York</option><option value="UTC" ${state.profile.timezone === "UTC" ? "selected" : ""}>Coordinated Universal Time</option><option value="Asia/Colombo" ${state.profile.timezone === "Asia/Colombo" ? "selected" : ""}>Sri Lanka Time &middot; Colombo</option></select></label></div><div class="settings-actions"><span class="simulated-note">Profile edits aren’t sent to a server</span><button class="button button-primary" type="submit">Save profile</button></div></form></div>`;
}

function render() {
  const signedIn = state.signedIn || state.connected;
  document.querySelector("#app-shell").classList.toggle("auth-layout", !signedIn);
  document.body.classList.toggle("auth-view", !signedIn);
  setTopbar();
  renderNav();
  paintIcons();
  if (!signedIn) {
    main.innerHTML = authScreen();
    return;
  }
  const demo = state.demoMode && !state.connected;
  const views = {
    overview: overviewScreen,
    invoice: demo ? demoInvoiceScreen : invoiceScreen,
    finding: demo ? demoFindingScreen : findingScreen,
    review: demo ? demoReviewScreen : reviewScreen,
    decision: demo ? demoDecisionScreen : decisionScreen,
    integrations: integrationsScreen,
    settings: settingsScreen,
    team: teamScreen,
    profile: profileScreen,
  };
  main.innerHTML = (views[state.screen] || overviewScreen)();
}

function requestKey() {
  return globalThis.crypto?.randomUUID?.() || `review-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

async function refreshState({ quiet = false } = {}) {
  state.conflict = null;
  await loadInvoice({ quiet });
}

async function createProposal() {
  if (!state.finding || !state.evidence || state.pending) return;
  state.pending = true;
  state.error = null;
  render();
  try {
    state.proposal = await api(`/v1/findings/${encodeURIComponent(state.finding.finding_id)}/proposals`, {
      method: "POST",
      body: { expected_evidence_digest: state.evidence.evidence_digest },
    });
    const snapshot = await api("/v1/invoices/demo_issuer/inv_jul_001");
    applySnapshot(snapshot);
    state.pending = false;
    state.screen = "review";
    state.conflict = null;
    render();
    announce(`Proposal ${state.proposal.proposal_id} loaded from the API.`);
  } catch (error) {
    state.pending = false;
    if (error.status === 409 && error.code === "stale_evidence") {
      try { await loadInvoice({ quiet: true }); } catch { /* Keep the original conflict visible. */ }
      state.screen = "finding";
      state.conflict = { title: "409 · stale_evidence.", message: "Evidence was refreshed. Review the updated source bundle before confirming a new proposal." };
      state.error = null;
      render();
    } else {
      state.error = error;
      render();
    }
  }
}

async function investigate() {
  if (!state.finding || !state.evidence || state.pending) return;
  state.pending = true;
  state.error = null;
  render();
  try {
    state.investigator = await api(`/v1/findings/${encodeURIComponent(state.finding.finding_id)}/investigations`, {
      method: "POST",
      body: { evidence_digest: state.evidence.evidence_digest },
    });
    state.pending = false;
    render();
  } catch (error) {
    state.pending = false;
    state.error = error;
    render();
  }
}

async function decide(decision, { newKey = false } = {}) {
  const proposal = selectedProposal();
  if (!proposal || state.pending || proposal.status !== "proposed") return;
  state.pending = true;
  state.error = null;
  state.screen = "review";
  render();
  try {
    const body = {
      decision,
      request_key: requestKey(),
      expected_proposal_hash: proposal.proposal_hash,
    };
    const result = await api(`/v1/proposals/${encodeURIComponent(proposal.proposal_id)}/decisions`, { method: "POST", body });
    state.lastApproval = result;
    const snapshot = await api("/v1/invoices/demo_issuer/inv_jul_001");
    applySnapshot(snapshot);
    state.pending = false;
    state.screen = "decision";
    state.conflict = null;
    render();
    announce(`${result.status} decision recorded.`);
  } catch (error) {
    state.pending = false;
    if (error.status === 409 && error.code === "stale_proposal") {
      try { await loadInvoice({ quiet: true }); } catch { /* Keep the original conflict visible. */ }
      state.screen = "review";
      state.conflict = { title: "409 · stale_proposal.", message: "The proposal was refreshed from the server. Review the current amount and confirm again." };
      state.error = null;
      render();
    } else {
      state.error = error;
      render();
    }
  }
}

async function replay() {
  if (state.pending) return;
  state.pending = true;
  state.error = null;
  state.replayResult = null;
  render();
  try {
    const dispositions = [];
    const importer = isImporterSession();
    if (importer) {
      const fixture = await fetchCanonicalFixture();
      for (const group of fixture) {
        const result = await api("/v1/imports", { method: "POST", body: group });
        dispositions.push(...result.results.map((item) => item.disposition));
      }
    }
    await loadInvoice({ quiet: true });
    let adjustmentId = selectedAdjustment()?.adjustment_id || null;
    const proposal = selectedProposal();
    if (!importer && proposal?.status === "approved") {
      const repeated = await api(`/v1/proposals/${encodeURIComponent(proposal.proposal_id)}/decisions`, {
        method: "POST",
        body: { decision: "approve", request_key: requestKey(), expected_proposal_hash: proposal.proposal_hash },
      });
      adjustmentId = repeated.adjustment_id;
      await loadInvoice({ quiet: true });
    }
    state.replayResult = {
      dispositions: importer
        ? `${dispositions.length} source records: ${dispositions.join(", ")}`
        : "Source imports skipped for reviewer session; reconciliation refreshed.",
      adjustmentId,
    };
    state.pending = false;
    state.screen = "decision";
    render();
    announce("Replay finished; the server snapshot is unchanged.");
  } catch (error) {
    state.pending = false;
    state.error = error;
    render();
  }
}

async function repeatApproval() {
  const proposal = selectedProposal();
  if (!proposal || proposal.status !== "approved" || state.pending) return;
  state.pending = true;
  state.error = null;
  render();
  try {
    const repeated = await api(`/v1/proposals/${encodeURIComponent(proposal.proposal_id)}/decisions`, {
      method: "POST",
      body: { decision: "approve", request_key: requestKey(), expected_proposal_hash: proposal.proposal_hash },
    });
    await loadInvoice({ quiet: true });
    state.replayResult = { dispositions: "No source rows changed.", adjustmentId: repeated.adjustment_id };
    state.pending = false;
    state.screen = "decision";
    render();
    announce(`Retry returned ${repeated.adjustment_id}.`);
  } catch (error) {
    state.pending = false;
    state.error = error;
    render();
  }
}

function enterDemo({ name, email, workspace } = {}) {
  state.demoMode = true;
  state.signedIn = true;
  state.connected = false;
  state.token = "";
  state.session = null;
  state.error = null;
  state.authMessage = "";
  state.demoDecision = null;
  state.screen = "overview";
  state.profile = {
    ...state.profile,
    ...(name ? { name } : {}),
    ...(email ? { email } : {}),
  };
  if (workspace) state.workspace.name = workspace;
  render();
  announce("Preview mode is active. Decisions and settings stay in this browser session.");
}

function signOut() {
  if (state.connected && state.authMode === "oidc") {
    startConnection();
    return;
  }
  state.signedIn = false;
  state.demoMode = false;
  state.connected = false;
  state.token = "";
  state.session = null;
  state.invoice = null;
  state.authPage = "login";
  state.authMessage = "";
  state.error = null;
  state.demoDecision = null;
  render();
}

async function perform(action) {
  if (action === "connect") return startConnection();
  if (action === "live-login") return startConnection();
  if (action === "live-signup") return startConnection({ signup: true });
  if (action === "enter-demo") return enterDemo();
  if (action === "sign-out") return signOut();
  if (action === "toggle-sidebar") {
    document.querySelector(".app-shell").classList.toggle("sidebar-open");
    return;
  }
  if (action === "toggle-profile") {
    const menu = document.querySelector("#profile-menu");
    menu.hidden = !menu.hidden;
    document.querySelector("#profile-trigger").setAttribute("aria-expanded", String(!menu.hidden));
    return;
  }
  if (action === "forgot-password") {
    announce("Password recovery is handled by your identity provider when live sign-in is configured.");
    return;
  }
  if (action === "help-auth") {
    announce("Choose “Explore the sample workspace” to review the UI without connecting an account.");
    return;
  }
  if (action === "period-info") {
    announce("This product preview uses the synthetic July 2026 invoice.");
    return;
  }
  if (action === "invite-member") {
    announce("Invite flow preview only. No email was sent.");
    return;
  }
  if (action === "demo-approve" || action === "demo-reject") {
    state.demoDecision = action === "demo-approve" ? "approved" : "rejected";
    render();
    announce(`Preview decision ${state.demoDecision}. No billing record was changed.`);
    return;
  }
  if (action === "demo-replay") {
    announce("Preview replay complete. Sample invoice and finding are unchanged.");
    return;
  }
  if (action === "reload") {
    try { await refreshState(); } catch { /* Error is rendered in the invoice view. */ }
  }
  if (action === "preview") return createProposal();
  if (action === "investigate") return investigate();
  if (action === "approve") return decide("approve");
  if (action === "reject") return rejectDialog.showModal();
  if (action === "replay") return replay();
  if (action === "repeat-approval") return repeatApproval();
}

document.addEventListener("click", (event) => {
  const authPage = event.target.closest("[data-auth-page]");
  if (authPage) {
    state.authPage = authPage.dataset.authPage;
    state.authMessage = "";
    state.error = null;
    render();
    return;
  }
  const settingsTab = event.target.closest("[data-settings-tab]");
  if (settingsTab) {
    state.settingsTab = settingsTab.dataset.settingsTab;
    render();
    return;
  }
  const action = event.target.closest("[data-action]");
  if (action) { perform(action.dataset.action); return; }
  const screen = event.target.closest("[data-screen]");
  if (screen) go(screen.dataset.screen);
});

document.querySelector("#sidebar-backdrop").addEventListener("click", () => {
  document.querySelector(".app-shell").classList.remove("sidebar-open");
});

document.addEventListener("submit", (event) => {
  const form = event.target;
  if (form.id === "auth-demo-form") {
    event.preventDefault();
    const data = new FormData(form);
    const registering = form.dataset.mode === "register";
    const password = String(data.get("password") || "");
    if (registering && password !== String(data.get("password-confirm") || "")) {
      state.authMessage = "Those passwords don’t match. Try again.";
      render();
      return;
    }
    if (registering) {
      enterDemo({ name: String(data.get("name") || "Alex Morgan"), email: String(data.get("email") || "alex.morgan@example.com"), workspace: String(data.get("workspace") || "Northstar Systems") });
    } else {
      enterDemo({ email: String(data.get("email") || "alex.morgan@example.com") });
    }
    return;
  }
  if (form.id === "profile-form") {
    event.preventDefault();
    const data = new FormData(form);
    state.profile.name = String(data.get("name") || state.profile.name).trim();
    state.profile.email = String(data.get("email") || state.profile.email).trim();
    state.profile.timezone = String(data.get("timezone") || state.profile.timezone);
    render();
    announce("Profile updated in this preview session.");
    return;
  }
  if (form.id === "settings-form") {
    event.preventDefault();
    const data = new FormData(form);
    if (state.settingsTab === "notifications") {
      state.preferences.emailAlerts = data.has("emailAlerts");
      state.preferences.weeklyDigest = data.has("weeklyDigest");
      state.preferences.securityAlerts = data.has("securityAlerts");
      render();
      announce("Notification preferences updated in this preview session.");
      return;
    }
    state.workspace.name = String(data.get("workspaceName") || state.workspace.name).trim();
    state.workspace.timezone = String(data.get("timezone") || state.workspace.timezone);
    state.workspace.currency = String(data.get("currency") || state.workspace.currency);
    render();
    announce("Workspace settings updated in this preview session.");
  }
});

document.querySelector("#confirm-reject").addEventListener("click", async (event) => {
  event.preventDefault();
  rejectDialog.close();
  await decide("reject");
});

document.querySelector("#help-button").addEventListener("click", () => announce("Walkthrough: invoice → evidence → adjustment review → decision and replay."));
async function initialize() {
  try {
    const response = await fetch(`${state.apiBase}/v1/config`, { cache: "no-store", credentials: "omit" });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new ApiError(response.status, payload);
    }
    state.authConfig = await response.json();
    state.authMode = state.authConfig.auth_mode;
    state.apiBase = (state.authConfig.api_base_url || state.apiBase).replace(/\/+$/, "");
    if (state.authMode === "oidc") {
      if (state.authConfig.public_origin !== window.location.origin) {
        throw new Error("The dashboard and API must use the configured public origin.");
      }
      const accessToken = await window.BillingAuth.completeCallback(state.authConfig);
      if (accessToken) {
        state.token = accessToken;
        state.session = null;
        await loadInvoice({ quiet: true });
      }
    }
  } catch (error) {
    if (!loopback || error instanceof ApiError && error.status === 503) {
      state.error = error instanceof ApiError ? error : new ApiError(0, { code: "oidc_login_failed", message: error.message });
    }
  }
  render();
}

initialize();
render();
