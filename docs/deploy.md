# Server deployment runbook (TLS reverse proxy, OIDC)

> For a single-machine, loopback-only installation with persistent stores,
> both engines and the web in containers, use the Compose distribution
> (`make dist-secrets dist-up`), its backup/restore runbook and the native
> engine tarball in [distribution.md](distribution.md). This runbook covers
> remote exposure. On a host, initialize each store with
> `ANGA_DB_URL=… ANGA_ROOT=/opt/anga anga-rust init-db` (or `anga-python
> init-db`); both are idempotent.

This runbook exposes Angá beyond loopback with `AUTH_MODE=oidc` behind a TLS
terminating reverse proxy. Local mode remains loopback-only and must never be
proxied. The web process is the only public application port: it serves the
SvelteKit build, proxies engine HTTP calls, authenticates OIDC sessions and
handles WebSocket upgrades on the same origin.

- Migration: scenario files, branch-changing forks, non-spatial Escrow Relay and
  participant commands extend the engine contract (see [runtime.md](runtime.md)
  and [contract.md](contract.md)). Membership edits use `/admin/members` or
  the configured JSON/SQLite store. Phases 17–18 made every `database/*.sql`
  idempotent (`IF NOT EXISTS`) without changing tables; both `init-db`
  commands were run against a store created from the previous SQL and
  succeeded.

## Topology

```text
browser --https/wss--> reverse proxy (Caddy/Nginx, :443)
                           |
                           +--> 127.0.0.1:3000  apps/web server.js (OIDC BFF + proxy)
                                                   +--> 127.0.0.1:8101 Python engine
                                                   +--> 127.0.0.1:8102 Rust engine
                                                   +--> PostgreSQL 19 + pgvector (engines only)
       browser --https------> OIDC issuer (Muira or compatible)
```

- Publish only 80/443 (or the proxy's listening ports) on the public interface.
- Engines stay on loopback (`127.0.0.1:8101`/`8102`) and reject `Origin`; only
  `server.js` talks to them. Database ports stay loopback or private.
- `ORIGIN` is the exact public browser origin (`https://anga.example`). It is
  used for CSRF origin checks and WebSocket origin validation; a mismatch
  returns `403 cross_origin` or rejects the WebSocket upgrade.

## 1. Prerequisites and secrets

- Linux host with DNS pointing `anga.example` to it, ports 80/443 reachable,
  Node 26, Python 3.14 + uv, Rust 1.100, Docker/Compose if using the container
  path, and PostgreSQL 19 + pgvector for the engines.
- Create a dedicated `anga` service user and directories:

```sh
sudo useradd --system --home /opt/anga --shell /usr/sbin/nologin anga
sudo install -d -o anga -g anga -m 750 /opt/anga /etc/anga
```

- Generate the cookie signing secret and keep it out of shell history/logs:

```sh
sudo -u anga sh -c 'openssl rand -base64 48 > /etc/anga/session_secret'
sudo chmod 600 /etc/anga/session_secret
```

- Write `/etc/anga/memberships.json` (`chmod 600`, owner `anga`). Map the
  Muira `sub` (UUID from Muira's `/v1/auth/me` or the ID token, never e-mail)
  to `evaluator` or to `participant` with the bound resident and explicit run
  IDs. See [auth.md](auth.md). Example:

```json
{
	"members": {
		"019f0000-0000-7000-8000-000000000001": { "role": "evaluator" },
		"019f0000-0000-7000-8000-000000000002": {
			"role": "participant",
			"agentId": "carlos",
			"runs": ["fd-receipt-py", "fd-receipt-rs", "fd-rumor-py", "fd-rumor-rs"]
		}
	}
}
```

The store (JSON file or SQLite) is re-read on every request and WebSocket
upgrade: editing it (or using `/admin/members`) applies immediately, including
revocations. For SQLite set `ANGA_MEMBERSHIP_DB=/etc/anga/memberships.sqlite`
and mount a persisted directory.

## 2. Register the OIDC client

In Muira (admin console or `POST /v1/clients` while signed in as a
`tenant_admin`), create a confidential client:

- **Redirect URI (exact, including path):**
  `https://anga.example/auth/callback`
- **Scopes:** `openid profile email` (or the configured `OIDC_SCOPES`).
- **Access policy:** `tenant_members` with members invited to the tenant, or
  `any_user` if access is controlled only by Angá's membership file.
- Save the `client_id` and the one-time `client_secret` in the protected env
  file; Muira stores only the secret hash and cannot show it again.
- If the issuer is a local/self-hosted instance with a private CA, make the
  Node process trust it (for example `NODE_EXTRA_CA_CERTS=/etc/anga/ca.pem`)
  and verify with `node -e "fetch('https://issuer/.well-known/openid-configuration').then(r=>console.log(r.status))"`.

## 3. Build and configure the web app

```sh
sudo git clone <repo> /opt/anga/app
cd /opt/anga/app
sudo -u anga make build        # Rust debug binaries + Python venv for engine commands
sudo -u anga npm --prefix apps/web ci --no-audit --no-fund
sudo -u anga npm --prefix apps/web run check
sudo -u anga npm --prefix apps/web test
sudo -u anga npm --prefix apps/web run build
```

Create `/etc/anga/anga.env` (`chmod 640`, owner `root`, group `anga`):

```sh
AUTH_MODE=oidc
HOST=127.0.0.1
PORT=3000
ORIGIN=https://anga.example

OIDC_ISSUER=https://auth.example
OIDC_CLIENT_ID=<client_id>
OIDC_CLIENT_SECRET=<client_secret>
OIDC_REDIRECT_URI=https://anga.example/auth/callback
OIDC_SCOPES=openid profile email
SESSION_SECRET=<contents of /etc/anga/session_secret>
ANGA_MEMBERSHIP_FILE=/etc/anga/memberships.json
# Optional SQLite alternative (takes precedence): ANGA_MEMBERSHIP_DB=/etc/anga/memberships.sqlite

ANGA_PYTHON_URL=http://127.0.0.1:8101
ANGA_RUST_URL=http://127.0.0.1:8102
NODE_ENV=production
```

`server.js` fails fast at startup if required OIDC variables or `ORIGIN` are
missing, or if local mode is given a non-loopback `HOST`. Start engines and
their PostgreSQL stores with the project's engine commands/containers before
the web service. For an isolated engine stack, `DOCKER_CONTEXT=rootless make
local` is for local development only; in production run the two engine
processes under your service manager with persistent PostgreSQL and bind
their HTTP ports to loopback (the engine servers bind the address they are
configured with; do not expose them on `0.0.0.0`). Keep the web app
single-instance unless you share `ANGA_MEMBERSHIP_FILE` and `SESSION_SECRET`
across instances (the session cookie is stateless).

Create `/etc/systemd/system/anga-web.service`:

```ini
[Unit]
Description=Anga web (OIDC BFF + proxy)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=anga
Group=anga
WorkingDirectory=/opt/anga/app/apps/web
EnvironmentFile=/etc/anga/anga.env
ExecStart=/usr/bin/node server.js
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/opt/anga/app/apps/web/.svelte-kit

[Install]
WantedBy=multi-user.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now anga-web
curl -sS -D - -o /dev/null http://127.0.0.1:3000/ | head -5
# Expect: HTTP/1.1 303 ... location: /auth/login?returnTo=%2F
```

## 4. TLS reverse proxy

The examples are ready to adapt; keep the `Host` header and forward WebSocket
upgrades on `/api/ws/`. `server.js` sets `Secure` cookies from the HTTPS
`OIDC_REDIRECT_URI`; the proxy must preserve HTTPS externally.

### Caddy (automatic HTTPS)

Copy [`deploy/Caddyfile.example`](../deploy/Caddyfile.example) to
`/etc/caddy/Caddyfile`, replace `anga.example`, then:

```sh
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Caddy proxies both HTTP requests and WebSocket upgrades to `127.0.0.1:3000`
and keeps `Host`/`X-Forwarded-Proto` without extra configuration.

### Nginx + certbot

Copy [`deploy/nginx-anga.conf.example`](../deploy/nginx-anga.conf.example) to
`/etc/nginx/sites-available/anga`, adjust `server_name` and certificate
paths, then:

```sh
sudo ln -s /etc/nginx/sites-available/anga /etc/nginx/sites-enabled/anga
sudo certbot --nginx -d anga.example
sudo nginx -t && sudo systemctl reload nginx
```

Key Nginx requirements:

- `proxy_http_version 1.1` and `Upgrade`/`Connection` headers for `/api/ws/`
  (see the `map` in the example), with `proxy_read_timeout 3600s` and
  `proxy_buffering off` so live events are not delayed.
- Forward `Host` and `X-Forwarded-Proto https` for normal requests.
- Limit request bodies (`client_max_body_size 128k`; the engine proxy caps
  payloads at 64 KiB).
- Keep security headers: HSTS, `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: strict-origin-when-cross-origin`; optionally add
  `Content-Security-Policy` after checking the PixiJS/assets path.

### Docker web container behind a host proxy

`compose.web.yaml` binds `127.0.0.1:3000` by default (`WEB_HOST=127.0.0.1`)
and uses host networking so the proxy can reach loopback engines. In OIDC
mode set `AUTH_MODE=oidc`, `WEB_ORIGIN=https://anga.example`, all OIDC
variables, `SESSION_SECRET`, `ANGA_MEMBERSHIP_FILE`, and mount the membership
file into the container (for example an override with
`volumes: ["/etc/anga/memberships.json:/etc/anga/memberships.json:ro"]` and
`ANGA_MEMBERSHIP_FILE=/etc/anga/memberships.json`). Verify with:

```sh
docker compose -f compose.web.yaml --env-file /etc/anga/anga.env config
docker compose -f compose.web.yaml --env-file /etc/anga/anga.env up --build -d
```

## 5. Smoke checks

Run these after proxy reload and after every deploy:

```sh
# Public origin redirects anonymous page requests to OIDC login.
curl -sS -D - -o /dev/null https://anga.example/ | head -6
curl -sS -o /dev/null -w 'lab=%{http_code} redirect=%{redirect_url}\n' https://anga.example/lab
# Session API is unauthenticated until login.
curl -sS -o /dev/null -w 'session=%{http_code}\n' https://anga.example/auth/session
# Local mode guards are not in play; only proxy ports should be public.
ss -ltnp | grep -E ':(80|443|3000|8101|8102)\b'
```

Expected: `/` returns `303` to `/auth/login?returnTo=...`, `/auth/session`
returns `401` (JSON) without a session, and public listeners are only the
proxy (and SSH); `3000`, `8101`, `8102` listen on `127.0.0.1` only.

Then in a browser:

1. Open `https://anga.example/`, complete Muira login/consent, confirm the
   callback returns to Jandaia and the auth chip shows the name and role.
2. As evaluator: open `/lab`, advance a run or create a live pair; live
   WebSocket chip reaches `WebSocket conectado` over `wss://`.
3. As participant: `/lab` redirects to `/?auth_denied=lab`; only the bound
   resident's rows are visible; devtools `GET /auth/session` shows
   `membership.role: "participant"` and the explicit `runs` list.
4. Sign out; `/` returns to the OIDC login and `/auth/session` is `401`.
5. Check `journalctl -u anga-web -n 100` and proxy logs for `cross_origin`,
   `engine_unavailable`, `verification_failed` or callback errors.

## 6. Operations, rotation and rollback

- **Membership changes**: edit the JSON file or use the evaluator-only
  `/admin/members` page (requires step-up MFA via `/auth/step-up`); no restart
  is required (next request/upgrade re-reads the store). For JSON validate
  with `python3 -m json.tool /etc/anga/memberships.json >/dev/null`; for SQLite
  keep the file on a persisted volume with one web writer.
- **Session and refresh tokens**: the 8 h `anga_session` cookie slides
  transparently from the encrypted 30 d `anga_refresh` cookie (rotated on each
  use; reuse revokes the token family). Logout revokes the refresh token when
  the issuer exposes `revocation_endpoint` and clears both cookies.
- **MFA / admin**: `/admin/members` and `/api/admin/members` require an
  evaluator session with `user.mfa=true`. Users without MFA are sent through
  `/auth/step-up` (`acr_values=mfa`); ensure the issuer has MFA configured.
- **Session secret rotation**: replace `SESSION_SECRET` in `anga.env` and
  restart `anga-web`; all sessions are invalidated and users re-authenticate.
- **OIDC client secret rotation**: in Muira use `POST
  /v1/clients/{id}/secret` with an overlap window, update
  `OIDC_CLIENT_SECRET`, restart, verify login, then revoke the old secret.
- **Logout**: clears the local HttpOnly cookies and attempts refresh-token
  revocation; Muira's own SSO session remains active until expired or revoked
  in Muira. There is no RP-initiated logout endpoint in the current discovery
  document.
- **Participant commands**: participants act only as their bound resident at
  active ticks (`1 <= current_tick < last_tick`); messages/transfers require
  that run ID in their `runs` allow-list (use `/admin/members` to add it).
- **Rollback**: keep the previous release directory (or container image tag)
  and swap back, then restart `anga-web`. Keep the same `SESSION_SECRET`
  during rollback to avoid forcing re-login; schema/engine migrations are not
  part of the web build.
- **Backups**: back up `/etc/anga/memberships.json` and Muira's database (for
  identity/session policy) separately from engine PostgreSQL stores. The web
  process itself has no database.

## 7. Troubleshooting

| Symptom | Likely cause / fix |
| --- | --- |
| Web exits with `Local mode ... loopback HOST` | `AUTH_MODE` still `local` or `HOST` is `0.0.0.0`; set `AUTH_MODE=oidc` and `HOST=127.0.0.1`. |
| `403 cross_origin` on POST or WS rejected | `ORIGIN` must equal the browser origin exactly (`https://anga.example`, no trailing slash); proxy must preserve `Host`. |
| Callback `verification_failed` | `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_REDIRECT_URI`, clock skew or issuer JWKS mismatch; check logs (tokens are never logged). |
| Callback `invalid_state` / `login_expired` | Cookies blocked/expired, or the login took longer than 10 minutes; retry. Check HTTPS/`Secure` cookie settings. |
| `not_member` | `sub` missing/invalid in `/etc/anga/memberships.json`; participant needs `agentId` and `runs` array. |
| Login loops / `consent_required` | Use the Muira frontend flow or grant consent in the app; verify user allowed by client `access_policy`. |
| WebSocket `502`/`503` or reconnects | Proxy lacks WebSocket upgrade headers or `proxy_read_timeout`; engine not listening on loopback. |
| Participant gets stale/extra data after role change | File edited incorrectly; check JSON validity and `sub`; each request re-reads it, restart only if filesystem caching is in play. |
| `engine_unavailable` in UI | `ANGA_PYTHON_URL`/`ANGA_RUST_URL` wrong or engine not running; check `curl http://127.0.0.1:8101/ready`. |

See [auth.md](auth.md) for the OIDC/membership contract and
[design-system.md](design-system.md) for UI validation.
