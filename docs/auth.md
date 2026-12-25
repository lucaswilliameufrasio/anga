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
| `SESSION_SECRET` | `oidc` | At least 32 characters; signs session/login-transaction cookies and derives the AES-GCM key for the encrypted refresh cookie. |
| `ANGA_MEMBERSHIP_FILE` | `oidc` unless DB set | Path to the JSON membership/role file described below. Atomic writes with `0600` permissions. |
| `ANGA_MEMBERSHIP_DB` | no | Optional path to a SQLite database (Node built-in `node:sqlite`) used instead of the JSON file when set; table `members(sub, role, agent_id, runs)` is created automatically. Use a persisted volume in containers and a single writer/instance. |
| `ANGA_EMBEDDINGS_URL` | no | Optional bge-m3 server checked by the Lab's new-run dialog; empty disables that option. |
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
   redirect URIs, 8 h lifetime, HMAC-SHA256) and, when the provider returned a
   refresh token, `anga_refresh` (Path `/`, HttpOnly, SameSite=Lax, Secure,
   30 d, AES-256-GCM encrypted with a key derived from `SESSION_SECRET`),
   clears the transaction cookie, then redirects to `returnTo`. Failures
   redirect to `/auth/denied?reason=...` with localized copy (PT-BR/EN).
5. `GET /auth/session` returns `{mode, authenticated, user, membership}` for
   the frontend auth chip or `401`/`403` without a valid session/membership.
6. `POST /auth/logout` requires same-origin `Origin` (when present), best-effort
   revokes the refresh token at the discovered `revocation_endpoint`, expires
   session/refresh/transaction cookies and redirects to `/auth/signed-out`.
7. `POST /auth/refresh` (JSON request, same-origin) decrypts `anga_refresh`,
   exchanges it with `grant_type=refresh_token`, verifies the rotated `id_token`
   (`iss`/`aud`/`exp`/`alg`, no nonce on refresh) and requires the provider to
   return a new refresh token. It replaces both cookies atomically; a reused or
   revoked refresh token fails with `401` and clears cookies. Hooks also use
   the refresh cookie to slide an expired short session transparently on the
   next page/API request, and `loadAuth` retries `/auth/refresh` on `401`.
   Requests that carry the same refresh token share one exchange while it runs
   and for 10 s after it succeeds, so a late request does not trigger the
   issuer's reuse detection and end the session. This is per web process;
   failures are not kept, and signing out drops the kept results.
8. `GET /auth/step-up?returnTo=/admin/members` starts a second authorization
   with `acr_values=mfa`; the callback requires `amr` to include `mfa` and marks
   the session `user.mfa=true`. If the current session lacks MFA the provider
   is asked for a fresh sign-in; the transaction cookie carries
   `purpose:"step_up"`. Refreshing never promotes MFA (the issuer repeats the
   original `amr` context).
9. `/auth/denied` and `/auth/signed-out` are public SvelteKit pages for clear
   sign-in failures and logout confirmation.

Session validity is stateless, but the membership store (JSON file or SQLite)
is read on every request and every WebSocket upgrade, so removing a member or
changing their role/runs takes effect immediately. The refresh cookie is
encrypted rather than signed-only so its token value is never exposed to
browser scripts.

## Membership and roles

`ANGA_MEMBERSHIP_DB` (SQLite) takes precedence when set; otherwise
`ANGA_MEMBERSHIP_FILE` JSON is used. The JSON format is keyed by Muira `sub`:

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
  endpoints (create/advance/fork, model profiles, responses, stream). After
  step-up MFA (`user.mfa=true`) the evaluator can open `/admin/members` from
  the `Membros`/`Members` auth-chip link or call `/api/admin/members` to list,
  upsert (`PUT /api/admin/members/{sub}`) and delete
  (`DELETE /api/admin/members/{sub}`) memberships in the active store. The
  admin API is deny-by-default (`403` without evaluator role or MFA; `409`
  for self-delete/self-demotion; `422` for invalid subs/participants without
  runs). File writes use a temp file + rename with mode `0600`.
- **participant** — must name a bound resident `agentId` and an explicit
  `runs` allow-list. A missing/invalid `agentId` or `runs` array makes the
  membership invalid (deny by default). The participant UI is Jandaia only:
  `/lab` and `/admin` redirect to restricted Jandaia, the resident selector
  is locked to the bound agent, the Lab link is hidden and the Jandaia
  inspector exposes the participant composer (message/transfer) for active
  runs (`1 <= current_tick < last_tick`).
- Unknown subjects, malformed entries, missing files and revoked memberships
  are denied (`403`); requests without a valid session are `401` on API/WS and
  redirect to `/auth/login` on pages.

## Authorization and filtering

Authentication and membership are enforced before the SvelteKit engine proxy
(`/api/engine/*`) and again in the raw WebSocket upgrade proxy (`server.js`),
including reconnects.

| Surface | Evaluator | Participant |
| --- | --- | --- |
| Pages | `/`, `/lab`, `/admin/members` | `/` (restricted); `/lab` and `/admin/members` → redirect |
| `GET /api/engine/*/ready` | allowed | allowed |
| `POST .../runs/{id}/state`, `checkpoints/query`, `stream` | full response | only runs in `runs`; filtered response |
| `POST .../runs/{id}/commands` | allowed | only runs in `runs` and body `agent_id` must equal bound resident (`403 agent_forbidden` otherwise) |
| Run creation, `advance`, `fork`, checkpoint creation, profile/respond/reply, model usage, all other engine paths | allowed | `403` |
| `WS /api/ws/{engine}/runs/{id}/stream/ws` | allowed | run must be in `runs`; upstream frames filtered |
| `GET /api/admin/members`, `PUT/DELETE /api/admin/members/{sub}` | evaluator + `mfa=true` only | `403`; admin page redirects |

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

- Unit tests: `cd apps/web && npm test` (`node --test tests`, 14 passing)
  cover token signing/tamper/expiry, cookie attributes, `returnTo`
  sanitization, membership parsing/deny-by-default, JSON-file and SQLite
  membership stores, encrypted refresh token roundtrip/tamper/expiry, all
  projection fields, stream cursor preservation, origin/loopback checks,
  session/membership/MFA authentication and OIDC config validation, plus
  participant slot/intervention projections. `make web-check` runs these with
  Svelte check, Prettier/ESLint and the adapter-node build.
- Playwright OIDC E2E: `make web-e2e` runs the existing local live tests plus
  `e2e/oidc.spec.ts` against a real `server.js` in `AUTH_MODE=oidc` and a local
  fake OIDC issuer (`e2e/fake-idp.mjs`) that signs real RS256 tokens and
  models refresh rotation/reuse revocation and `amr`/`acr_values=mfa`. It
  covers the full login/consent-page redirect, PKCE/token exchange/JWKS/nonce
  verification, evaluator access, logout, wrong-nonce rejection, step-up MFA
  gate, admin membership CRUD, refresh rotation + reuse rejection + sliding
  session renewal, participant Jandaia layout lock/API filtering/mutation
  denial/WS filtering, participant message/transfer commands and own-agent
  enforcement, and WS rejection for unassigned runs.
- Real local Muira validation (2026-12-19, protocol + UI): against a
  disposable database and ephemeral Muira backend (`127.0.0.1:19898`) with
  the real Muira Vue frontend (`127.0.0.1:5173`) and an Angá OIDC server
  (`127.0.0.1:3002`), driven by Playwright. First validation used the running
  local Muira issuer for discovery +
  JWKS + authorization/token endpoints, choose-account redirect/`from`,
  callback exchange, RS256 verification, filtered participant state/WS and
  logout. The UI validation then completed Muira `/setup` (super-admin +
  TOTP enrollment and recovery codes), registered a real Angá client with
  redirect `http://127.0.0.1:3002/auth/callback`, logged in through
  `/login` with a TOTP/recovery second factor, granted consent on the real
  consent screen, and reached `/admin/members` with `user.mfa=true`.
  Through that session it exercised admin membership create/list/delete,
  refresh rotation with reuse rejection (`401 refresh_failed`, valid session
  preserved), step-up `/auth/step-up` (already-MFA exchange), logout, and
  revoked/rotated refresh failure after logout (ephemeral Muira DB showed two
  refresh tokens, both revoked). Ephemeral backend/frontend, temporary
  database and test rows were removed afterwards; the user's local Muira
  service was not modified.
- Negative startup checks: `AUTH_MODE=local HOST=0.0.0.0 node server.js` exits
  1 explaining loopback-only local mode; `AUTH_MODE=oidc` without required
  variables exits 1 naming the missing configuration.

Limits and follow-ups: JSON-file and SQLite membership stores are
single-writer shared storage rather than a clustered database service (use one
web instance or shared volume); revocation/membership changes apply on the
next request/upgrade and there is no central session denylist, though rotating
`SESSION_SECRET` invalidates all sessions and refresh reuse revokes the token
family; concurrent refreshes within one server process are single-flighted
(`src/lib/server/refresh.js`) so parallel requests do not trigger rotation
reuse, while multiple web instances still need a shared store/coordinator;
step-up MFA depends on the issuer honoring `acr_values=mfa` and returning
`amr` containing `mfa`; the Lab remains evaluator-only; participant commands
cover messages/transfers at active ticks and slot claim/hand-back, without
model auto-replies; engine slots gate commands by `controller` while occupied
(the BFF injects the session `sub`) and hand-back revokes the BFF run grant;
a released/vacant slot returns to baseline/evaluator access; TLS termination
and operations are documented in [deploy.md](deploy.md).
