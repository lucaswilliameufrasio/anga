# Authentication and server mode

Angá has two access modes selected by `AUTH_MODE`:

- **`local` (default)** — unauthenticated, loopback-only development and
  single-machine inspection. `server.js` defaults `HOST` to `127.0.0.1` and
  refuses to start when `HOST` is not a loopback address. SvelteKit hooks also
  reject non-loopback `Host` headers and cross-origin browser commands. Do not
  expose local mode through a reverse proxy.
- **`oidc`** — remote/server mode. Every page, engine API request and
  WebSocket upgrade requires a signed HttpOnly session created from an OIDC
  Authorization Code + PKCE flow. Muira is the reference issuer, but any
  standards-compliant OIDC provider exposing RS256 discovery/JWKS works.

The browser never receives OIDC tokens. The SvelteKit adapter-node server is a
Backend-for-Frontend (BFF) that performs the code exchange, validates the ID
token and stores only an HMAC-signed session cookie.

## Configuration

| Variable | Required | Meaning |
| --- | --- | --- |
| `AUTH_MODE` | no | `local` (default) or `oidc`. |
| `HOST` / `PORT` | no | Bind address/port; default `127.0.0.1:3000`. Local mode rejects non-loopback `HOST`. |
| `ORIGIN` | in `oidc` server startup | Public web origin, e.g. `https://anga.example`. Used by SvelteKit API CSRF checks and WebSocket origin validation. |
| `OIDC_ISSUER` | `oidc` | Issuer base URL; discovery is fetched from `<issuer>/.well-known/openid-configuration`. |
| `OIDC_CLIENT_ID` | `oidc` | Registered confidential client ID. Also the expected ID-token `aud`. |
| `OIDC_CLIENT_SECRET` | `oidc` | Client secret used with `client_secret_post` at the token endpoint. Keep server-side. |
| `OIDC_REDIRECT_URI` | `oidc` | Exact registered callback URL, e.g. `https://anga.example/auth/callback`. HTTPS sets `Secure` on auth/session cookies. |
| `OIDC_SCOPES` | no | Default `openid profile email`. |
| `SESSION_SECRET` | `oidc` | At least 32 characters; signs session and login-transaction cookies. |
| `ANGA_MEMBERSHIP_FILE` | `oidc` | Path to the JSON membership/role file described below. |
| `ANGA_PYTHON_URL`, `ANGA_RUST_URL` | no | Loopback engine base URLs (`http://127.0.0.1:8101`, `:8102` by default). |
| `PUBLIC_PYTHON_WS_URL`, `PUBLIC_RUST_WS_URL` | no | Optional public WebSocket URL overrides (default is same-origin proxy). |

Register a confidential client with Muira (or your issuer) for the exact
redirect URI. For a local Muira development instance with the public issuer
`https://<host>:<port>`, `OIDC_REDIRECT_URI` may be
`http://127.0.0.1:3001/auth/callback` (Muira accepts `http` on loopback for
development). In production use HTTPS and set `HOST` explicitly when binding
beyond loopback. Container deployment can use `compose.web.yaml`; in `oidc`
mode set `WEB_HOST`/`AUTH_MODE`, the OIDC variables and mount the membership
file (for example `-v "$PWD/memberships.json:/etc/anga/memberships.json:ro"`
with `ANGA_MEMBERSHIP_FILE=/etc/anga/memberships.json`).

## OIDC flow (Muira compatible)

Implemented by server routes under `src/routes/auth/`:

1. `GET /auth/login?returnTo=/lab` builds a signed 10-minute transaction
   cookie (`anga_auth_tx`, Path `/auth`, HttpOnly, SameSite=Lax) with random
   `state`, `nonce` and PKCE `S256` verifier, then redirects to the issuer's
   discovered `authorization_endpoint`. `returnTo` is sanitized to a local
   absolute path.
2. `GET /auth/callback` validates the transaction cookie expiry and `state`
   in constant time, handles `access_denied`/provider errors, and exchanges the
   one-time `code` at the discovered `token_endpoint` with
   `client_secret_post` + PKCE `code_verifier`.
3. The returned `id_token` is verified with `jose`: protected header
   `alg=RS256` and `kid`, key from the issuer JWKS (one refresh on an unknown
   `kid`), `iss == OIDC_ISSUER`, `aud == OIDC_CLIENT_ID`, `exp` with 30 s
   clock tolerance, and the exact `nonce` from the transaction. AKP/ML-DSA or
   non-RSA keys in the JWKS are ignored for this RS256 verifier. Identity is
   taken only from `sub`; `email_verified` is preserved as a claim.
4. `sub` must resolve to a membership entry (below). On success the response
   sets `anga_session` (Path `/`, HttpOnly, SameSite=Lax, Secure for HTTPS
   redirect URIs, 8 h lifetime, HMAC-SHA256) and clears the transaction
   cookie, then redirects to `returnTo`. Failures redirect to
   `/auth/denied?reason=...` with localized copy (PT-BR/EN).
5. `GET /auth/session` returns `{mode, authenticated, user, membership}` for
   the frontend auth chip or `401`/`403` without a valid session/membership.
6. `POST /auth/logout` requires same-origin `Origin` (when present), expires
   both cookies and redirects to `/auth/signed-out`.

The BFF does not request or persist Muira refresh tokens; after the 8 h session
expires the person signs in again. Session validity is stateless, but the
membership file is re-read on every HTTP request and every WebSocket upgrade,
so removing a member or changing their role/runs takes effect immediately.
`/auth/denied` and `/auth/signed-out` are public SvelteKit pages for clear
sign-in failures and logout confirmation.

## Membership and roles

`ANGA_MEMBERSHIP_FILE` is JSON keyed by Muira `sub`:

```json
{
	"members": {
		"019f...-evaluator-sub": {
			"role": "evaluator"
		},
		"019f...-participant-sub": {
			"role": "participant",
			"agentId": "carlos",
			"runs": ["fd-receipt-py", "fd-receipt-rs", "fd-rumor-py", "fd-rumor-rs"]
		}
	}
}
```

- **evaluator** — full access to `/lab`, all runs and all engine proxy
  endpoints (create/advance/fork, model profiles, responses, stream).
- **participant** — must name a bound resident `agentId` and an explicit
  `runs` allow-list. A missing/invalid `agentId` or `runs` array makes the
  membership invalid (deny by default). The participant UI is Jandaia only:
  `/lab` redirects to `/?auth_denied=lab`, the resident selector is locked to
  the bound agent, and the Lab link is hidden.
- Unknown subjects, malformed entries, missing files and revoked memberships
  are denied (`403`); requests without a valid session are `401` on API/WS and
  redirect to `/auth/login` on pages.

## Authorization and filtering

Authentication and membership are enforced before the SvelteKit engine proxy
(`/api/engine/*`) and again in the raw WebSocket upgrade proxy (`server.js`),
including reconnects.

| Surface | Evaluator | Participant |
| --- | --- | --- |
| Pages | `/`, `/lab`, auth pages | `/` (restricted), auth pages; `/lab` → redirect |
| `GET /api/engine/*/ready` | allowed | allowed |
| `POST .../runs/{id}/state`, `checkpoints/query`, `stream` | full response | only runs in `runs`; filtered response |
| Run creation, `advance`, `fork`, checkpoint creation, profile/respond/reply, model usage, all other engine paths | allowed | `403` |
| `WS /api/ws/{engine}/runs/{id}/stream/ws` | allowed | run must be in `runs`; upstream frames filtered |

A participant request whose body `run_id` does not match the path `run_id`
returns `409` before forwarding. Engine proxy responses are `Cache-Control:
no-store` so authenticated projections are never shared-cached.

Participant projections (`apps/web/src/lib/server/restrict.js`) remove private
and evaluator data at the server boundary:

- Run state: `agents` only contains the bound resident.
- Checkpoint snapshots: `agents`, `perceptions`, `memories`,
  `memory_evidence`, `memory_unpins`, `beliefs`, `relationships`, `profiles`,
  `emotions` and `reflection_sources` are filtered to the bound `agent_id`.
  `model_profiles` is emptied, and `state_digest` is returned as `null` (full
  state digests are evaluator data).
- Snapshot/stream events: scenario events with `visible_to` are shown only
  when the bound resident is listed (events without `visible_to` keep the
  runtime default of being public). Dialogues are shown only to their speaker
  or recipient, with provider/model/cassette/digest/usage/evidence fields
  stripped down to `id`, `kind`, `tick`, `speaker`, `to`, `subject_id`, `text`
  and `action`.
- Streams: `checkpoint` and `maintenance` entries are dropped (digests and
  cross-agent retired IDs); filtered batches and WebSocket frames preserve the
  original `after_seq`/`next_seq`/`has_more` cursors so reconnect/resume still
  advances. WebSocket frames are rewritten on the fly with a small RFC 6455
  frame parser; upstream `permessage-deflate` is disabled so frames can be
  inspected and rewritten. Upstream cookies/authorization/origin headers are
  never forwarded.

The Vite dev server proxy does not implement the WebSocket authentication
boundary; use `node server.js` (production build) for server-mode validation or
deployment. Local mode remains unauthenticated loopback-only.

## Validation and evidence

- Unit tests: `cd apps/web && npm test` (`node --test tests`, 10 passing)
  cover token signing/tamper/expiry, cookie attributes, `returnTo`
  sanitization, membership parsing/deny-by-default, all projection fields,
  stream cursor preservation, origin/loopback checks, session/membership
  authentication and OIDC config validation. `make web-check` runs these with
  Svelte check, Prettier/ESLint and the adapter-node build.
- Playwright OIDC E2E: `make web-e2e` runs the existing local live tests plus
  `e2e/oidc.spec.ts` against a real `server.js` in `AUTH_MODE=oidc` and a local
  fake OIDC issuer (`e2e/fake-idp.mjs`) that signs real RS256 tokens. It
  covers the full login/consent-page redirect, PKCE/token exchange/JWKS/nonce
  verification, evaluator access, logout, wrong-nonce rejection, participant
  Jandaia layout lock/API filtering/mutation denial/WS filtering and WS
  rejection for unassigned runs.
- Real local Muira validation (2026-12-19): against the locally cloned and
  running Muira issuer (`https://ursoc.tailb475ac.ts.net:8444`, discovery +
  JWKS + authorization/token endpoints), with a disposable test client/user
  and pre-granted consent in the local dev database. `GET /auth/login` reached
  real Muira discovery; Muira's choose-account redirect carried the BFF
  `state`/PKCE/nonce and, after following its `from` (`prompt=none`, the same
  step the frontend's "continue as" action performs), issued a real code.
  The callback exchanged it at Muira `/oauth/token`, verified the real RS256
  ID token via JWKS and created a session mapped to the test `sub`; evaluator
  baseline runs were seeded through the authenticated proxy; changing the
  membership file to participant `carlos` filtered checkpoint/state data and
  rejected `advance` with `403`; a real authenticated WebSocket connected and
  returned filtered frames; logout cleared the session (`401`). The local
  Muira frontend was not running, so its choose-account/consent screens were
  represented by the pre-authorized consent row and following the `from` URL;
  all protocol endpoints and tokens were the real local Muira. Test rows were
  removed afterwards.
- Negative startup checks: `AUTH_MODE=local HOST=0.0.0.0 node server.js` exits
  1 explaining loopback-only local mode; `AUTH_MODE=oidc` without required
  variables exits 1 naming the missing configuration.

Limits and follow-ups: membership is a server-side JSON file rather than a
database/admin UI; revocation works on the next request/upgrade but there is
no central session denylist; refresh tokens/step-up MFA are not implemented;
the Lab remains evaluator-only and participant write actions (messages,
transfers) are future engine/UI work; TLS termination/reverse-proxy runbook is
still tracked in [design-system.md](design-system.md).
