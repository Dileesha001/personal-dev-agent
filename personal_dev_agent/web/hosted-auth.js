/* Included only in the packaged hosted frontend, before app.js. */
(() => {
  'use strict';
  let configuration;
  let accessToken = null;
  let refreshToken = null;
  let expiresAt = 0;
  const key = 'agent-oauth-transaction';
  const encode = bytes => btoa(String.fromCharCode(...bytes)).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', '');
  const random = () => encode(crypto.getRandomValues(new Uint8Array(32)));
  const ready = (async () => {
    const response = await fetch('/auth-config.json', {cache: 'no-store', signal: AbortSignal.timeout(8000)});
    if (!response.ok) throw new Error('Hosted login configuration is unavailable.');
    configuration = await response.json();
    if (!/^https:\/\/[a-z0-9-]+\.auth\.ap-southeast-2\.amazoncognito\.com$/.test(configuration.domain) ||
        !/^[a-z0-9]{1,128}$/.test(configuration.clientId)) throw new Error('Invalid hosted login configuration.');
    const query = new URLSearchParams(location.search);
    if (!query.has('code') && !query.has('error')) return;
    const saved = sessionStorage.getItem(key);
    sessionStorage.removeItem(key);
    history.replaceState(null, '', '/');
    let transaction;
    try { transaction = JSON.parse(saved); } catch {}
    if (!transaction || query.get('state') !== transaction.state ||
        !/^[A-Za-z0-9_-]{43}$/.test(transaction.verifier) ||
        !Number.isFinite(transaction.created) || Date.now() - transaction.created > 600000 ||
        transaction.created > Date.now()) throw new Error('Login expired. Start login again.');
    if (query.has('error')) throw new Error('Hosted login was cancelled or denied.');
    const tokenResponse = await fetch(configuration.domain + '/oauth2/token', {
      method: 'POST', headers: {'Content-Type': 'application/x-www-form-urlencoded'},
      body: new URLSearchParams({grant_type: 'authorization_code', client_id: configuration.clientId,
        code: query.get('code'), code_verifier: transaction.verifier, redirect_uri: location.origin + '/'}),
      signal: AbortSignal.timeout(8000)
    });
    if (!tokenResponse.ok) throw new Error('Login exchange failed. Start login again.');
    const tokens = await tokenResponse.json();
    if (tokens.token_type !== 'Bearer' || typeof tokens.access_token !== 'string' ||
        tokens.access_token.length > 16384 || !Number.isFinite(tokens.expires_in) ||
        tokens.expires_in <= 0 || tokens.expires_in > 3600) throw new Error('Invalid login response.');
    if (typeof tokens.refresh_token !== 'string' || tokens.refresh_token.length > 16384)
      throw new Error('Invalid login response.');
    accessToken = tokens.access_token;
    refreshToken = tokens.refresh_token;
    expiresAt = Date.now() + tokens.expires_in * 1000;
    // Tokens remain in memory. Reload requires login; Cognito can reuse its SSO session.
  })();
  window.hostedAuth = {
    ready,
    async login() {
      await ready;
      const verifier = random();
      const state = random();
      sessionStorage.setItem(key, JSON.stringify({verifier, state, created: Date.now()}));
      const challenge = encode(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier))));
      const url = new URL(configuration.domain + '/oauth2/authorize');
      url.search = new URLSearchParams({response_type: 'code', client_id: configuration.clientId,
        redirect_uri: location.origin + '/', scope: 'openid email aws.cognito.signin.user.admin', state,
        code_challenge_method: 'S256', code_challenge: challenge});
      location.assign(url.href);
    },
    async request(path, options = {}) {
      await ready;
      if (!path.startsWith('/api/') || path.includes('..')) throw new Error('Invalid API path.');
      if (!accessToken || Date.now() >= expiresAt) return new Response('{"error":"Owner login required"}', {status: 401});
      const headers = new Headers(options.headers);
      headers.set('Authorization', 'Bearer ' + accessToken);
      return fetch(path, {...options, headers});
    },
    async logout() {
      await ready;
      if (refreshToken) {
        const revoked = await fetch(configuration.domain + '/oauth2/revoke', {
          method: 'POST', headers: {'Content-Type': 'application/x-www-form-urlencoded'},
          body: new URLSearchParams({token: refreshToken, client_id: configuration.clientId}),
          signal: AbortSignal.timeout(8000)});
        if (!revoked.ok) throw new Error('Logout could not be confirmed. Try again.');
      }
      accessToken = null;
      refreshToken = null;
      expiresAt = 0;
      sessionStorage.removeItem(key);
      const url = new URL(configuration.domain + '/logout');
      url.search = new URLSearchParams({client_id: configuration.clientId, logout_uri: location.origin + '/'});
      location.assign(url.href);
    }
  };
})();
