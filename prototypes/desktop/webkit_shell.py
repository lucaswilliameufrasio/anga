#!/usr/bin/python3
"""Minimal WebKitGTK desktop shell for the Angá web client (prototype).

Opens the web client of a running Compose distribution in a native GTK window
backed by the system WebKitGTK (the engine Tauri/wry embed on Linux). Uses
only system packages (GTK 3, WebKitGTK 4.1, PyGObject); nothing is installed.

    prototypes/desktop/webkit_shell.py http://127.0.0.1:3000/

With --probe OUT.json it loads /world, presses play, samples frame intervals
for five seconds, optionally saves a --snapshot PNG and exits; run it under
`xvfb-run` on machines without a display. See docs/desktop.md.
"""

import argparse
import json
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import GLib, Gtk, WebKit2  # noqa: E402

PROBE = """
const deadline = performance.now() + 60000;
while (!document.querySelector('.inspector')) {
  if (performance.now() > deadline) throw new Error('world page did not load');
  await new Promise((r) => setTimeout(r, 250));
}
await new Promise((r) => setTimeout(r, 1500));
const play = [...document.querySelectorAll('.timeline button')]
  .find((b) => /Reproduzir|Play/.test(b.getAttribute('aria-label') || ''));
if (play) play.click();
const times = await new Promise((resolve) => {
  const t = []; const start = performance.now();
  function frame(now) { t.push(now); if (now - start < 5000) requestAnimationFrame(frame); else resolve(t); }
  requestAnimationFrame(frame);
});
const intervals = times.slice(1).map((v, i) => v - times[i]).sort((a, b) => a - b);
const pick = (q) => intervals[Math.min(intervals.length - 1, Math.floor(q * intervals.length))];
const canvas = document.querySelector('canvas');
return JSON.stringify({
  user_agent: navigator.userAgent,
  frames: intervals.length,
  median_ms: Number(pick(0.5).toFixed(2)),
  p95_ms: Number(pick(0.95).toFixed(2)),
  canvas: canvas ? { width: canvas.width, height: canvas.height } : null,
  advanced: !/tick 0\\b/.test(document.querySelector('.timeline').innerText),
  webgl: !!document.createElement('canvas').getContext('webgl2'),
});
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("--probe", help="write a frame-interval report and exit")
    parser.add_argument("--snapshot", help="PNG of the window after probing")
    args = parser.parse_args()
    window = Gtk.Window(title="Angá")
    window.set_default_size(1440, 900)
    view = WebKit2.WebView()
    settings = view.get_settings()
    settings.set_enable_webgl(True)
    settings.set_hardware_acceleration_policy(WebKit2.HardwareAccelerationPolicy.ALWAYS)
    window.add(view)
    window.connect("destroy", Gtk.main_quit)
    status = {"code": 0}

    def finish(code: int) -> None:
        status["code"] = code
        Gtk.main_quit()

    def snapshot_done(source, result, _data):
        surface = source.get_snapshot_finish(result)
        surface.write_to_png(args.snapshot)
        finish(0)

    def probe_done(source, result, _data):
        try:
            value = source.call_async_javascript_function_finish(result)
            report = json.loads(value.to_string())
        except GLib.Error as error:
            print(f"probe failed: {error.message}", file=sys.stderr)
            finish(1)
            return
        report["webkitgtk"] = "{}.{}.{}".format(
            WebKit2.get_major_version(), WebKit2.get_minor_version(), WebKit2.get_micro_version()
        )
        with open(args.probe, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
            handle.write("\n")
        print(json.dumps(report))
        if args.snapshot:
            view.get_snapshot(
                WebKit2.SnapshotRegion.VISIBLE,
                WebKit2.SnapshotOptions.NONE,
                None,
                snapshot_done,
                None,
            )
        else:
            finish(0)

    def loaded(_view, event):
        if args.probe and event == WebKit2.LoadEvent.FINISHED:
            view.call_async_javascript_function(
                PROBE, -1, None, None, None, None, probe_done, None
            )

    view.connect("load-changed", loaded)
    target = args.url.rstrip("/") + "/world?branch=festival&tick=0" if args.probe else args.url
    view.load_uri(target)
    window.show_all()
    if args.probe:
        GLib.timeout_add_seconds(120, lambda: finish(2) or False)
    Gtk.main()
    return status["code"]


if __name__ == "__main__":
    sys.exit(main())
