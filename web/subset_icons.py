"""Build-time: cut the Phosphor icon fonts down to the icons the app uses.

The full fonts hold about 1,500 icons per weight (155 + 132 KB, plus 170 KB of
CSS); the app shows a few hundred at most. Every word in the app's own JS, HTML
and CSS that is also an icon name counts as used: icon names appear as plain
strings ("play", "ph-play", icon: "queue"), never built from pieces, so this
keeps every icon the app can show, plus a few that merely share a word with it.

Usage: python subset_icons.py <static folder>   (reads and rewrites <static>/vendor)
"""
import re
import sys
from pathlib import Path

from fontTools import subset

WEIGHTS = {"light": "Phosphor-Light", "fill": "Phosphor-Fill"}
# One icon rule of Phosphor's CSS: .ph-light.ph-play:before { content: "\e3d0"; }
RULE = re.compile(r'\.ph-(?:light|fill)\.ph-([a-z0-9-]+):before\s*\{\s*content:\s*"\\([0-9a-f]+)";\s*\}\s*', re.I)
WORD = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# Icon names written out as icons: icon("play"), icon: "play", class ph-play.
NAMED = re.compile(r'icon\(\s*"([a-z0-9-]+)"|icon:\s*"([a-z0-9-]+)"|\bph-([a-z0-9-]+)')


def app_files(static: Path):
    """The app's own JS, HTML and CSS files (not the vendor folder)."""
    return [p for p in static.rglob("*") if p.suffix in (".js", ".html", ".css") and "vendor" not in p.parts]


def unknown_icons(static: Path, known: set[str]) -> list[str]:
    """Icon names the app writes out that Phosphor does not have (a typo shows as an empty icon)."""
    named = set()
    for path in app_files(static):
        for m in NAMED.finditer(path.read_text(encoding="utf-8")):
            named.add(next(g for g in m.groups() if g))
    return sorted(named - known - {"light", "fill"})


def used_words(static: Path) -> set[str]:
    """Every word in the app's own JS, HTML and CSS, also without a "ph-" in front."""
    words: set[str] = set()
    for path in app_files(static):
        words.update(WORD.findall(path.read_text(encoding="utf-8").lower()))
    return words | {w[3:] for w in words if w.startswith("ph-")}


def cut(vendor: Path, weight: str, words: set[str]) -> tuple[int, int]:
    """Rewrite the weight's CSS and font with only the used icons; (kept, all) icon counts."""
    css_path, font_path = vendor / f"phosphor-{weight}.css", vendor / f"{WEIGHTS[weight]}.woff2"
    css = css_path.read_text(encoding="utf-8")
    rules = list(RULE.finditer(css))
    if not rules:
        raise SystemExit(f"no icon rules found in {css_path}: Phosphor's CSS changed shape")
    kept = [m for m in rules if m.group(1) in words]
    head = css[:rules[0].start()]
    css_path.write_text(head + "".join(m.group(0) for m in kept), encoding="utf-8")

    options = subset.Options()
    options.flavor = "woff2"
    options.layout_features = []      # the CSS uses code points, not ligature names
    options.name_IDs = ["*"]
    font = subset.load_font(str(font_path), options)
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=[int(m.group(2), 16) for m in kept])
    subsetter.subset(font)
    subset.save_font(font, str(font_path), options)
    return len(kept), len(rules)


def main() -> None:
    """Refuse unknown icon names, then cut both weights and say how much is left."""
    static = Path(sys.argv[1])
    vendor = static / "vendor"
    known = {m.group(1) for w in WEIGHTS for m in RULE.finditer((vendor / f"phosphor-{w}.css").read_text(encoding="utf-8"))}
    unknown = unknown_icons(static, known)
    if unknown:
        raise SystemExit(f"icons Phosphor does not have: {', '.join(unknown)}")
    words = used_words(static)
    for weight in WEIGHTS:
        kept, total = cut(vendor, weight, words)
        size = (vendor / f"{WEIGHTS[weight]}.woff2").stat().st_size
        print(f"phosphor {weight}: kept {kept} of {total} icons, font {size // 1024} KB")


if __name__ == "__main__":
    main()
