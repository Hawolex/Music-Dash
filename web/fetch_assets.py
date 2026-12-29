"""Build-time download of the self-hosted fonts and icon font.

Runs once in the Dockerfile so the running app never calls out to a CDN.
  - Archivo (variable: weight 100-900, width 62-125) for all UI text
  - JetBrains Mono for the SQL editor and its result grid
  - Phosphor Icons (light + fill) as an icon font
"""
import re
import sys
import urllib.request
from pathlib import Path

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "static/vendor")
FONTSOURCE = "https://cdn.jsdelivr.net/fontsource/fonts"
PHOSPHOR = "https://cdn.jsdelivr.net/npm/@phosphor-icons/web@2.1.1/src"

FILES = {
    "archivo-latin.woff2": f"{FONTSOURCE}/archivo:vf@latest/latin-wdth-normal.woff2",
    "archivo-latin-ext.woff2": f"{FONTSOURCE}/archivo:vf@latest/latin-ext-wdth-normal.woff2",
    "archivo-latin-italic.woff2": f"{FONTSOURCE}/archivo:vf@latest/latin-wdth-italic.woff2",
    "jetbrains-mono-400.woff2": f"{FONTSOURCE}/jetbrains-mono@latest/latin-400-normal.woff2",
    "jetbrains-mono-600.woff2": f"{FONTSOURCE}/jetbrains-mono@latest/latin-600-normal.woff2",
    "Phosphor-Light.woff2": f"{PHOSPHOR}/light/Phosphor-Light.woff2",
    "Phosphor-Fill.woff2": f"{PHOSPHOR}/fill/Phosphor-Fill.woff2",
}
CSS = {
    "phosphor-light.css": f"{PHOSPHOR}/light/style.css",
    "phosphor-fill.css": f"{PHOSPHOR}/fill/style.css",
}


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "musicweb-build"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, url in FILES.items():
        (OUT / name).write_bytes(get(url))
        print("fetched", name)
    for name, url in CSS.items():
        css = get(url).decode()
        # Point the @font-face at the local woff2 only (drop ttf/woff/svg variants).
        font = "Phosphor-Light.woff2" if "light" in name else "Phosphor-Fill.woff2"
        css = re.sub(r"src:\s*url\([^;]*;", f'src: url("{font}") format("woff2");', css, count=1)
        (OUT / name).write_text(css)
        print("fetched", name)


if __name__ == "__main__":
    main()
