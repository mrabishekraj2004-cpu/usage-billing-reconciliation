/**
 * Auth0 Post Login Action.
 * Set app_metadata.billing_role and app_metadata.billing_account_id only through
 * administrator-managed assignments. Never copy these values from user_metadata.
 */
exports.onExecutePostLogin = async (event, api) => {
  const role = event.user.app_metadata?.billing_role;
  const accountId = event.user.app_metadata?.billing_account_id;
  const allowedRoles = new Set(["billing_importer", "billing_reviewer", "billing_admin"]);

  if (!allowedRoles.has(role) || typeof accountId !== "string" || !accountId.trim()) {
    // Omit the required claims. The API rejects tokens that lack either claim.
    return;
  }

  api.accessToken.setCustomClaim("https://billing-demo.example/role", role);
  api.accessToken.setCustomClaim("https://billing-demo.example/account_id", accountId);
};
