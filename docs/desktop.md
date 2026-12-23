# Desktop feasibility · Phases 17–18

**Decision:** do not build a packaged desktop app yet. The supported desktop
entry point is the app-mode launcher over the Compose distribution
(`prototypes/desktop/launch.sh`). If a self-contained installer becomes a
requirement, use **Electron with engine and PostgreSQL sidecars**, after two
spikes: a bundled PostgreSQL 19 + pgvector sidecar per OS, and frame-time
measurements of `/world` with a GPU on the lowest target. Revisit Tauri only
if the web BFF is ported to Rust.

## What any desktop build must carry

- **PostgreSQL 19 + pgvector 1.0.0.** Both engines rely on the same schema,
  exact vector search and digest parity. Replacing it with an embedded store
  would fork the schema and break the parity contract, a one-way door. So a
  desktop build either needs Docker or must ship and supervise PostgreSQL
  binaries with pgvector compiled per OS/architecture.
- **The Node BFF.** `apps/web` uses adapter-node: `server.js` serves the
  build, proxies engine HTTP/WebSocket on the same origin and enforces the
  loopback/OIDC rules. A shell without Node must either bundle Node or port
  that logic.
- **The engines** (Python with its virtualenv, or only the Rust binary for a
  smaller build) and the scenario/SQL files.
- **A WebGL-capable view** for the PixiJS maps.

## Options compared

| Option | Reuses today | Must add | Evidence here |
|---|---|---|---|
| A. App-mode launcher + Compose distribution | Everything; no code changes | Docker and a Chromium-family browser on the user's machine | Works: Brave `--app` window over a fresh distribution under Xvfb ([capture](../prototypes/desktop/evidence/app-mode-launcher.png)) |
| B. Tauri 2 / wry (system WebView: WebKitGTK, WebView2, WKWebView) | Rust engine in-process or as sidecar; web build | Node sidecar for the BFF or a Rust port of it; PostgreSQL sidecar; `webkit2gtk-4.1` at runtime on Linux; Tauri crate tree (stable CLI 2.13.1 on npm) | WebKitGTK 2.54.2 shell renders and animates `/world` (WebGL2 on), median frame interval 32 ms under Xvfb software GL ([shot](screens/desktop-webkitgtk-prototype-1440x900.png), [data](../prototypes/desktop/evidence/webkitgtk-shell.json)) |
| C. Electron (bundled Chromium + Node) | BFF `server.js` unchanged in the main process; engines as child processes | PostgreSQL sidecar; Electron (45.8.2 on npm) and a packager; hardening (context isolation, no Node in the renderer) | Headless Chromium 161 renders `/world` with median 16.7 ms, p95 33.4 ms ([data](../prototypes/desktop/evidence/playwright-browsers.json)) |
| D. Native toolkit (egui, Slint, GTK) | Engines only | A second UI and a second art pipeline | Not prototyped: duplicates the whole interface |

Firefox 162 headless, for reference: median 17.1 ms, p95 33.2 ms. Playwright's
own WebKit build did not start on this host without installing system
packages (it asks for `libicu74` and `libxml2`), so the WebKit measurement
uses the system WebKitGTK shell instead.

### Reading the measurements

Probe: `apps/web/scripts/measure-world-frames.mjs` (Playwright) and
`prototypes/desktop/webkit_shell.py --probe` open `/world` on the festival
branch, press play and sample `requestAnimationFrame` intervals for five
seconds at 1440×900. Host: AMD Ryzen 9 7900, 61 GiB RAM, CachyOS
(Linux 7.3.4). All runs are headless or under Xvfb without GPU acceleration
(Mesa reported no DRI3), so they show that each engine loads, renders the
canvas and advances ticks; they are **not** production frame rates and the
Chromium/WebKitGTK gap may come from the different software paths. The
measurement the delivery plan asks for, frame times on the lowest real
target with its GPU, is still open.

## Why this recommendation

- A works today and is what researchers need to inspect runs on Linux; it
  inherits the distribution's isolation (loopback-only web, internal
  network, persistent volumes, backup/restore).
- For an installer, the PostgreSQL sidecar dominates size and effort for
  every shell. Once Node (for the BFF) and PostgreSQL are bundled, Tauri's
  size advantage mostly disappears, while Electron runs the existing BFF and
  one rendering engine on every OS with no port of the auth/proxy rules.
- B stays attractive if the BFF moves into Rust (the engine is already
  Rust), but that duplicates security-sensitive code and is not justified by
  the current evidence.

## Prototypes (no new dependencies)

```sh
prototypes/desktop/launch.sh                       # starts or reuses make dist-up, opens an app window
prototypes/desktop/webkit_shell.py http://127.0.0.1:3000/   # GTK 3 + WebKitGTK 4.1 + PyGObject
make desktop-probe BASE_URL=http://127.0.0.1:3000  # both probes against a running web client
```

The WebKitGTK shell uses only system packages already present on this host
(GTK 3.24.52, WebKitGTK 4.1 2.54.2, PyGObject); other machines need those
packages. Neither prototype was used interactively with a physical display:
both were verified under Xvfb.
