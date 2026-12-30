# tools/

Scripts for working on Music Dash itself. None of them is needed to run it.

## Checks before a commit

Run them from the repo root; each exits with code 1 when it has something to report.

| Script | What it reports |
|---|---|
| `python tools/check_py.py` | Python files that do not compile, imports a module never uses, names used but never defined or imported, `module.name` where our module has no such name, and functions, methods or classes without a docstring (`web/app`, `indexer/indexer`, `tools`). Standard library only |
| `node --expose-internals tools/check_js.js` | Front-end modules without a header comment, functions without an explaining comment on the line above, imported names a module never uses, and names a module uses without importing or declaring them (a forgotten import). Uses the parser that ships inside Node; nothing to install |
| `python tools/check_env.py` | Settings that do not line up: read by `compose.yml` but missing from `.env.example` or [docs/install.md](../docs/install.md) (or the other way round), a required one commented out, or one the code reads that `compose.yml` never hands to a container |
| `python tools/check_css.py` | Classes the web frontend creates with `h("tag.class")` that have no rule in `web/static/css/` (and are not listed as plain hooks). A lost block of rules otherwise goes unnoticed until a menu opens unstyled |

House rule ("code for humans"): every function says what it is for, in English, in a
docstring (Python) or a comment directly above it (JavaScript), so the code can be
reviewed by a person without running it. The checks above keep it that way.

## iPod model tables

`ipod_models_build.py` builds the iPod model lookup (`db/sql/ipod_models.sql`) and its
list (`docs/ipod-models.md`) from libgpod's `itdb_device.c` and `itdb.h`, given as
arguments, plus the newer iPods it lists itself (nano 7, touch 5 to 7). Run it again
with a newer libgpod to refresh both.

The three checks also run before every commit once the hook is switched on (once per clone):
`git config core.hooksPath tools/hooks` (see `tools/hooks/pre-commit`; `git commit --no-verify` skips it).
