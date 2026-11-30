(() => {
  const storageKey = "billing-oidc-transaction";

  function encodeBase64Url(bytes) {
    let binary = "";
    bytes.forEach((byte) => { binary += String.fromCharCode(byte); });
    return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
  }

  function decodeBase64Url(value) {
    const normalized = value.replace(/-/g, "+").replace(/_/g, "/");
    const binary = atob(normalized + "=".repeat((4 - normalized.length % 4) % 4));
    return Uint8Array.from(binary, (char) => char.charCodeAt(0));
  }

  function decodeJsonSegment(value) {
    return JSON.parse(new TextDecoder().decode(decodeBase64Url(value)));
  }

  function randomValue() {
    return encodeBase64Url(crypto.getRandomValues(new Uint8Array(32)));
  }

  function issuerUrl(issuer) {
    const url = new URL(issuer);
    if (url.protocol !== "https:" || url.search || url.hash) throw new Error("Auth0 issuer must be an HTTPS issuer URL.");
    return url.href;
  }

  async function metadata(config) {
    const issuer = issuerUrl(config.issuer);
    const discoveryUrl = `${issuer.endsWith("/") ? issuer : `${issuer}/`}.well-known/openid-configuration`;
    const response = await fetch(discoveryUrl, { cache: "no-store", credentials: "omit" });
    if (!response.ok) throw new Error("Auth0 discovery could not be loaded.");
    const document = await response.json();
    if (document.issuer !== issuer) throw new Error("Auth0 discovery issuer did not match configuration.");
    for (const endpoint of [document.authorization_endpoint, document.token_endpoint, document.jwks_uri]) {
      if (!endpoint || new URL(endpoint).protocol !== "https:") throw new Error("Auth0 endpoints must use HTTPS.");
    }
    return document;
  }

  async function login(config, { screenHint } = {}) {
    if (!config?.client_id || !config?.audience || !config?.redirect_uri) throw new Error("Auth0 client, audience, or callback URL is not configured.");
    const provider = await metadata(config);
    const verifier = randomValue();
    const state = randomValue();
    const nonce = randomValue();
    const challengeDigest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
    const challenge = encodeBase64Url(new Uint8Array(challengeDigest));
    sessionStorage.setItem(storageKey, JSON.stringify({ verifier, state, nonce }));
    const authorize = new URL(provider.authorization_endpoint);
    authorize.search = new URLSearchParams({
      client_id: config.client_id,
      redirect_uri: config.redirect_uri,
      response_type: "code",
      scope: "openid profile",
      audience: config.audience,
      code_challenge: challenge,
      code_challenge_method: "S256",
      state,
      nonce,
      ...(screenHint ? { screen_hint: screenHint } : {}),
    }).toString();
    window.location.assign(authorize.href);
  }

  async function verifyIdentityToken(token, provider, config, expectedNonce) {
    const parts = token.split(".");
    if (parts.length !== 3) throw new Error("Auth0 returned an invalid identity token.");
    const header = decodeJsonSegment(parts[0]);
    const claims = decodeJsonSegment(parts[1]);
    if (header.alg !== "RS256" || !header.kid) throw new Error("Auth0 used an unsupported identity token key.");
    const response = await fetch(provider.jwks_uri, { cache: "no-store", credentials: "omit" });
    if (!response.ok) throw new Error("Auth0 signing keys could not be loaded.");
    const keys = await response.json();
    const jwk = keys.keys?.find((item) => item.kid === header.kid && (!item.alg || item.alg === "RS256") && (!item.use || item.use === "sig"));
    if (!jwk) throw new Error("Auth0 identity token signing key was not found.");
    const key = await crypto.subtle.importKey("jwk", jwk, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]);
    const signedBytes = new TextEncoder().encode(`${parts[0]}.${parts[1]}`);
    const valid = await crypto.subtle.verify({ name: "RSASSA-PKCS1-v1_5" }, key, decodeBase64Url(parts[2]), signedBytes);
    const now = Math.floor(Date.now() / 1000);
    const audiences = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
    if (!valid || claims.iss !== issuerUrl(config.issuer) || !audiences.includes(config.client_id)
      || (audiences.length > 1 && claims.azp !== config.client_id)
      || !Number.isFinite(claims.exp) || claims.exp <= now
      || !Number.isFinite(claims.iat) || claims.iat > now + 60
      || (claims.nbf !== undefined && (!Number.isFinite(claims.nbf) || claims.nbf > now + 60))
      || claims.nonce !== expectedNonce || typeof claims.sub !== "string" || !claims.sub) {
      throw new Error("Auth0 identity token validation failed.");
    }
  }

  async function completeCallback(config) {
    const query = new URLSearchParams(window.location.search);
    const code = query.get("code");
    const returnedState = query.get("state");
    if (!code && !query.has("error")) return null;
    const transactionText = sessionStorage.getItem(storageKey);
    sessionStorage.removeItem(storageKey);
    try {
      if (query.has("error")) throw new Error("Auth0 sign-in was not completed.");
      if (!code || !transactionText) throw new Error("Auth0 sign-in state is missing; start sign-in again.");
      const transaction = JSON.parse(transactionText);
      if (!returnedState || returnedState !== transaction.state) throw new Error("Auth0 sign-in state did not match.");
      const provider = await metadata(config);
      const response = await fetch(provider.token_endpoint, {
        method: "POST",
        credentials: "omit",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: new URLSearchParams({
          grant_type: "authorization_code",
          client_id: config.client_id,
          code,
          redirect_uri: config.redirect_uri,
          code_verifier: transaction.verifier,
        }),
      });
      const tokens = await response.json().catch(() => ({}));
      if (!response.ok || !tokens.access_token || !tokens.id_token) throw new Error("Auth0 did not return an API access token.");
      await verifyIdentityToken(tokens.id_token, provider, config, transaction.nonce);
      return tokens.access_token;
    } finally {
      window.history.replaceState({}, document.title, window.location.pathname + window.location.hash);
    }
  }

  function logout(config) {
    sessionStorage.removeItem(storageKey);
    const url = new URL("v2/logout", `${issuerUrl(config.issuer).replace(/\/$/, "")}/`);
    url.search = new URLSearchParams({ client_id: config.client_id, returnTo: config.redirect_uri }).toString();
    window.location.assign(url.href);
  }

  function signup(config) {
    return login(config, { screenHint: "signup" });
  }

  window.BillingAuth = { login, signup, completeCallback, logout };
})();
