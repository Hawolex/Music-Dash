#!/usr/bin/env python3
"""Check that every setting is described in the same places.

A setting has to line up in four files, or it silently does nothing:

- compose.yml reads it from .env as ${NAME} and hands it to a container;
- docs/install.md explains it (the Fine-tuning table);
- .env.example shows the required ones (it is kept short on purpose: only what
  every server must fill in; a name it shows must be one compose.yml reads);
- the code reads it with os.environ.get("NAME").

On 2026-12-27 six settings turned out to be read by the code but never passed
on by compose.yml, so a value in .env had no effect, and one was missing from
the README (the settings table now lives in docs/install.md). This check
lists such gaps.

Run from the repository root before committing a change to the settings:

    python tools/check_env.py

Exit status 1 when something does not line up.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Read by the code but deliberately not a setting: test switches and values
# that only make sense inside the container image.
CODE_ONLY = {
    "MD_SQL_DIR",          # where the image keeps schema.sql
    "PODCASTS_DISABLED",   # test switch: no background feed refresh
    "MD_SETUP_WINDOW_S",   # test switch: a shorter setup window (release-test.sh)
}

# How the code reads a setting: os.environ.get("NAME"), os.environ["NAME"],
# os.getenv("NAME") and the indexer's helpers _float("NAME", ...) / _bool("NAME", ...).
READ = re.compile(r"""(?:environ\.get\(|environ\[|getenv\(|\b_(?:float|bool|int|str)\()\s*["']([A-Z][A-Z0-9_]*)["']""")


def read(name):
    """The text of a file in the repository root."""
    return (ROOT / name).read_text(encoding="utf-8")


def compose_settings(text):
    """({NAME read from .env}, {NAME that must have a value}) from compose.yml's ${NAME...} uses."""
    names = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)", text))
    required = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*):\?", text))
    return names, required


def container_names(text):
    """Every variable name compose.yml sets inside a container ("      NAME: value" lines)."""
    return set(re.findall(r"^\s+([A-Z][A-Z0-9_]*):", text, re.M))


def example_settings(text):
    """({NAME shown in .env.example}, {NAME shown without a leading "#"})."""
    shown = set(re.findall(r"^#?([A-Z][A-Z0-9_]*)=", text, re.M))
    active = set(re.findall(r"^([A-Z][A-Z0-9_]*)=", text, re.M))
    return shown, active


def code_settings():
    """{NAME: "path:line"} of the first place web/app or indexer reads each setting (see READ)."""
    found = {}
    for folder in ("web/app", "indexer"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for name in READ.findall(line):
                    found.setdefault(name, f"{path.relative_to(ROOT).as_posix()}:{n}")
    return found


def main():
    """Print every gap between compose.yml, .env.example, docs/install.md and the code; return the exit status."""
    compose = read("compose.yml")
    settings, required = compose_settings(compose)
    in_containers = container_names(compose)
    shown, active = example_settings(read(".env.example"))
    readme = set(re.findall(r"`([A-Z][A-Z0-9_]*)`", read("docs/install.md")))
    problems = []

    for name in sorted(shown - settings):
        problems.append(f"{name}: in .env.example, but compose.yml never reads it (a value would do nothing)")
    for name in sorted(settings - readme):
        problems.append(f"{name}: read by compose.yml, not explained in docs/install.md")
    for name in sorted(required - active):
        problems.append(f"{name}: required by compose.yml, but not filled in as a line of its own in .env.example")
    for name, where in sorted(code_settings().items()):
        if name not in in_containers and name not in CODE_ONLY:
            problems.append(f"{name}: read at {where}, but compose.yml does not hand it to a container")
    for name in sorted(CODE_ONLY & (settings | in_containers)):
        problems.append(f"{name}: listed as code-only in tools/check_env.py, yet compose.yml sets it")

    for p in problems:
        print(p)
    if problems:
        print(f"{len(problems)} problem(s)")
        return 1
    print(f"ok: {len(settings)} settings line up in compose.yml and docs/install.md, the required ones in .env.example; "
          f"the code reads nothing compose.yml does not pass on")
    return 0


if __name__ == "__main__":
    sys.exit(main())
