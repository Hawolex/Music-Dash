#!/usr/bin/env python3
"""List CSS classes the web frontend creates but never styles.

The frontend builds its markup with h("tag.class-a.class-b", ...) (web/static/js/dom.js).
A class named there without any rule in web/static/css/ is either a plain hook
(for querySelector, listed in HOOKS below) or a rule that got lost in an edit:
on 2026-12-26 a page redesign dropped the ".pl-menu" block and every "Add to
playlist" button silently stopped working, because its menu rendered unstyled
at the end of the page.

Run from the repository root before committing CSS changes:

    python tools/check_css.py

Exit status 1 when a class is unstyled and not listed as a hook.
"""

import re
import sys
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "web" / "static"

# Classes that are meant to have no rule: page wrappers and hooks used only from JS.
HOOKS = {
    "artist-loading", "artists-page", "copy-delete", "dupes-page", "favs-page",
    "hero-figure", "import-link", "import-page", "link", "pl-editor", "pl-find", "pl-find-genre",
    "pl-find-rating", "pl-find-stars", "pl-page", "pod-results", "pod-subs", "profile-stat",
    "results", "search", "sort-page", "sql-output", "sql-page", "switch-label", "users-panel",
}


def styled_classes() -> set[str]:
    """Every class name that appears in a selector of any stylesheet."""
    css = "\n".join(p.read_text(encoding="utf-8") for p in sorted((STATIC / "css").glob("*.css")))
    return set(re.findall(r"\.([a-zA-Z][\w-]*)", css))


def used_classes() -> dict[str, str]:
    """Class -> first file that creates it with h("tag.class")."""
    used: dict[str, str] = {}
    for path in sorted((STATIC / "js").rglob("*.js")):
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r'h\(\s*[`"]([a-z0-9]*(?:\.[\w-]+)+)', text):
            for cls in m.group(1).split(".")[1:]:
                # "avatar-" / "ph-" are the fixed part of a class finished at run time.
                if not cls.endswith("-"):
                    used.setdefault(cls, str(path.relative_to(STATIC.parent.parent)))
    return used


def main() -> int:
    """Print each unstyled class and each listed hook that has a rule by now; return the exit code.

    1 when a class is unstyled; a stale hook is only a note.
    """
    styled = styled_classes()
    missing = {c: f for c, f in used_classes().items() if c not in styled and c not in HOOKS}
    stale = sorted(c for c in HOOKS if c in styled)
    for cls, where in sorted(missing.items()):
        print(f"unstyled: .{cls}  (created in {where})")
    for cls in stale:
        print(f"note: .{cls} is listed as a hook but has a rule now; remove it from HOOKS")
    if not missing:
        print(f"ok: every class created with h() has a rule or is a listed hook ({len(HOOKS)} hooks)")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
