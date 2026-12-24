#!/usr/bin/env python3
"""Generate the 16x16 pixel-art avatars for the health and disasters residents.

Usage (from the repository root): ``python3 scripts/society_avatars.py``.
Writes ``apps/web/static/avatars/<id>.svg`` in the same layered style as the
existing avatars (background, hair, face, eyes, mouth, collar, clothes plus
one accessory). Palettes stay within the "Costa clara" tones. Deterministic:
running it twice produces identical files.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "apps/web/static/avatars"

# hair: "long" (to the shoulders), "short" or "cap"; accessory drawn last.
RESIDENTS = {
    "bia": {
        "bg": "#0e6e77",
        "hair": ("long", "#3b2417"),
        "skin": "#d9a27c",
        "shirt": "#e2553d",
        "trim": "#ffd166",
        "accessory": "net",
    },
    "caua": {
        "bg": "#254b63",
        "hair": ("cap", "#1f3a4d"),
        "skin": "#b9825f",
        "shirt": "#f4f1ea",
        "trim": "#2a9d8f",
        "accessory": "beard",
    },
    "lara": {
        "bg": "#2a9d8f",
        "hair": ("long", "#1c1a2b"),
        "skin": "#c98e6a",
        "shirt": "#3e6b85",
        "trim": "#f4f1ea",
        "accessory": "stripes",
    },
    "rui": {
        "bg": "#3e6b85",
        "hair": ("short", "#2b1c16"),
        "skin": "#c08a64",
        "shirt": "#ffd166",
        "trim": "#a93b2b",
        "accessory": "beard",
    },
    "ceci": {
        "bg": "#a93b2b",
        "hair": ("short", "#5c331f"),
        "skin": "#f0c29c",
        "shirt": "#2a9d8f",
        "trim": "#f4f1ea",
        "accessory": "stripes",
    },
    "naza": {
        "bg": "#b88746",
        "hair": ("long", "#2a1b2e"),
        "skin": "#8f5d43",
        "shirt": "#f4f1ea",
        "trim": "#e2553d",
        "accessory": "apron",
    },
    "joao-carpenter": {
        "bg": "#5c3a21",
        "hair": ("cap", "#e2553d"),
        "skin": "#eac09a",
        "shirt": "#3e6b85",
        "trim": "#b88746",
        "accessory": "apron",
    },
    "vito": {
        "bg": "#123247",
        "hair": ("short", "#d7dde5"),
        "skin": "#d9a27c",
        "shirt": "#254b63",
        "trim": "#ffcf8a",
        "accessory": "scope",
    },
}


def rect(x: int, y: int, w: int, h: int, fill: str) -> str:
    return f'  <rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}"/>'


def avatar(spec: dict) -> str:
    style, hair = spec["hair"]
    rows = [f'  <rect width="16" height="16" fill="{spec["bg"]}"/>']
    if style == "cap":
        rows.append(rect(4, 2, 8, 2, hair))
        rows.append(rect(3, 3, 10, 1, hair))
    else:
        rows.append(rect(5, 2, 6, 2, hair))
    rows.append(rect(4, 4, 8, 5, spec["skin"]))
    if style == "long":
        rows.append(rect(3, 4, 2, 5, hair))
        rows.append(rect(11, 4, 2, 5, hair))
    elif style == "short":
        rows.append(rect(4, 4, 1, 2, hair))
        rows.append(rect(11, 4, 1, 2, hair))
    rows.append(rect(6, 6, 1, 1, "#1a1118"))
    rows.append(rect(9, 6, 1, 1, "#1a1118"))
    rows.append(rect(7, 8, 2, 1, "#b26050"))
    rows.append(rect(3, 9, 10, 3, spec["shirt"]))
    rows.append(rect(3, 9, 10, 1, spec["trim"]))
    rows.append(rect(2, 12, 12, 4, spec["shirt"]))
    accessory = spec["accessory"]
    if accessory == "beard":
        rows.append(rect(5, 8, 2, 1, hair))
        rows.append(rect(9, 8, 2, 1, hair))
    elif accessory == "stripes":
        rows.append(rect(2, 13, 12, 1, spec["trim"]))
        rows.append(rect(2, 15, 12, 1, spec["trim"]))
    elif accessory == "apron":
        rows.append(rect(5, 11, 6, 5, spec["trim"]))
    elif accessory == "net":
        for x in range(3, 13, 2):
            rows.append(rect(x, 13, 1, 1, spec["trim"]))
        for x in range(2, 14, 2):
            rows.append(rect(x, 14, 1, 1, spec["trim"]))
    elif accessory == "scope":
        rows.append(rect(12, 10, 3, 1, spec["trim"]))
        rows.append(rect(14, 9, 1, 3, spec["trim"]))
    head = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" '
        'viewBox="0 0 16 16" shape-rendering="crispEdges">'
    )
    return "\n".join([head, *rows, "</svg>", ""])


def main() -> None:
    for name, spec in RESIDENTS.items():
        (OUT / f"{name}.svg").write_text(avatar(spec))
        print(f"wrote apps/web/static/avatars/{name}.svg")


if __name__ == "__main__":
    main()
