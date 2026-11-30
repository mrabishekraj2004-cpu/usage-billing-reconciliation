import assert from "node:assert/strict";
import { createSign, generateKeyPairSync } from "node:crypto";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

test("browser OIDC flow uses PKCE, validates the ID token, and consumes callback state", async () => {
  const issuer = "https://tenant.example.auth0.com/";
  const config = {
    issuer,
    audience: "https://billing-api.example",
    client_id: "spa-client-id",
    redirect_uri: "https://billing-demo.vercel.app/prototype/",
  };
  const { privateKey, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const jwk = { ...publicKey.export({ format: "jwk" }), kid: "test-key", alg: "RS256", use: "sig" };
  const provider = {
    issuer,
    authorization_endpoint: issuer + "authorize",
    token_endpoint: issuer + "oauth/token",
    jwks_uri: issuer + "jwks",
  };
  const storage = new Map();
  let authorizationUrl;
  let exchangedForm;
  let cleanedUrl;
  let expectedNonce;
  let tamperSignature = false;

  global.sessionStorage = {
    getItem: (key) => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
    removeItem: (key) => storage.delete(key),
  };
  global.document = { title: "Billing demo" };
  global.window = {
    location: {
      search: "",
      pathname: "/prototype/",
      hash: "",
      assign: (url) => { authorizationUrl = url; },
    },
    history: { replaceState: (_state, _title, url) => { cleanedUrl = url; } },
  };
  global.fetch = async (url, options = {}) => {
    if (url === issuer + ".well-known/openid-configuration") {
      return { ok: true, json: async () => provider };
    }
    if (url === provider.jwks_uri) {
      return { ok: true, json: async () => ({ keys: [jwk] }) };
    }
    if (url === provider.token_endpoint) {
      exchangedForm = new URLSearchParams(options.body);
      const now = Math.floor(Date.now() / 1000);
      const payload = Buffer.from(JSON.stringify({
        iss: issuer,
        aud: config.client_id,
        sub: "auth0|reviewer-1",
        iat: now,
        exp: now + 300,
        nonce: expectedNonce,
      })).toString("base64url");
      const header = Buffer.from(JSON.stringify({ alg: "RS256", kid: jwk.kid })).toString("base64url");
      const signingInput = header + "." + payload;
      const signer = createSign("RSA-SHA256");
      signer.update(signingInput);
      signer.end();
      let signature = signer.sign(privateKey).toString("base64url");
      if (tamperSignature) signature = (signature[0] === "A" ? "B" : "A") + signature.slice(1);
      return {
        ok: true,
        json: async () => ({ access_token: "api-access-token", id_token: signingInput + "." + signature }),
      };
    }
    throw new Error("Unexpected request: " + url);
  };

  vm.runInThisContext(readFileSync(new URL("../prototype/auth.js", import.meta.url), "utf8"));
  await window.BillingAuth.login(config);
  const authorization = new URL(authorizationUrl);
  const transaction = JSON.parse(storage.get("billing-oidc-transaction"));
  expectedNonce = transaction.nonce;
  assert.equal(authorization.searchParams.get("audience"), config.audience);
  assert.equal(authorization.searchParams.get("response_type"), "code");
  assert.equal(authorization.searchParams.get("code_challenge_method"), "S256");
  assert.ok(authorization.searchParams.get("code_challenge"));

  window.location.search = "?code=one-time-code&state=" + encodeURIComponent(transaction.state);
  const accessToken = await window.BillingAuth.completeCallback(config);
  assert.equal(accessToken, "api-access-token");
  assert.equal(exchangedForm.get("code"), "one-time-code");
  assert.equal(exchangedForm.get("code_verifier"), transaction.verifier);
  assert.equal(storage.has("billing-oidc-transaction"), false);
  assert.equal(cleanedUrl, "/prototype/");

  await window.BillingAuth.login(config);
  window.location.search = "?code=one-time-code&state=incorrect";
  await assert.rejects(window.BillingAuth.completeCallback(config), /state did not match/);

  await window.BillingAuth.login(config);
  const finalTransaction = JSON.parse(storage.get("billing-oidc-transaction"));
  expectedNonce = finalTransaction.nonce;
  window.location.search = "?code=one-time-code&state=" + encodeURIComponent(finalTransaction.state);
  tamperSignature = true;
  await assert.rejects(window.BillingAuth.completeCallback(config), /identity token validation failed/);
});
