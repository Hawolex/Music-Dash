"""Development check for the Python code: reports what a reviewer should not have to find by hand.

Run from the repo root:  python tools/check_py.py

  - files that do not compile
  - imported names a module never uses
  - names a module uses but never defines or imports (a forgotten import only
    fails when that line runs, which can be long after a deploy)
  - `module.name` where the module is one of ours (from . import module) and
    defines no such name (a typo or a renamed function fails the same way)
  - functions, methods and classes without a docstring (every one should say
    what it is for; see the house rule "code for humans" in tools/README.md)

Exit code 1 when anything is reported. Uses only the standard library, so it
runs without the app's dependencies installed.
"""
import ast
import builtins
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FOLDERS = ("web/app", "indexer/indexer", "tools")


def unused_imports(tree: ast.Module) -> list[str]:
    """Names a module imports at top level but never mentions again."""
    imported = {}
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                continue
            for alias in node.names:
                imported[(alias.asname or alias.name).split(".")[0]] = node.lineno
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    used |= {n.value.id for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
    # Names in string annotations ("Editor") and in __all__ count as used.
    text = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    return [f"{line}: unused import {name}" for name, line in sorted(imported.items(), key=lambda kv: kv[1])
            if name not in used and not any(name in t for t in text)]


def undefined_names(tree: ast.Module) -> list[str]:
    """Names read somewhere in the module that nothing in it binds: not imported,
    assigned, defined or taken as a parameter anywhere, and not a builtin. Loose on
    purpose (any binding anywhere counts), so it never reports a name that works."""
    bound = set(dir(builtins)) | {"__file__", "__name__", "__doc__"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            bound |= {(a.asname or a.name).split(".")[0] for a in node.names}
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            bound.add(node.id)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound |= set(node.names)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            bound.add(node.rest)
    seen = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id not in bound:
            seen.setdefault(node.id, node.lineno)
    return [f"{line}: undefined name {name}" for name, line in sorted(seen.items(), key=lambda kv: kv[1])]


def _top_names(path: Path) -> set[str]:
    """Every name a module binds outside functions: defs, classes, assignments and
    imports, also inside top-level if/try/with blocks."""
    names = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
            continue
        for sub in ast.walk(node):
            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(sub.name)
            elif isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                names.add(sub.id)
            elif isinstance(sub, (ast.Import, ast.ImportFrom)):
                names |= {(a.asname or a.name).split(".")[0] for a in sub.names}
    return names


_TOP: dict = {}


def missing_attributes(tree: ast.Module, path: Path) -> list[str]:
    """`mod.name` where `mod` came in by a relative import of one of our own modules
    and that module has no such top-level name."""
    mods = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:
            base = path.parent
            for _ in range(node.level - 1):
                base = base.parent
            for alias in node.names:
                target = base.joinpath(*(node.module.split(".") if node.module else []), alias.name)
                for file in (target.with_suffix(".py"), target / "__init__.py"):
                    if file.exists():
                        mods[alias.asname or alias.name] = file
                        break
    out = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in mods
                and not node.attr.startswith("__")):
            file = mods[node.value.id]
            if file not in _TOP:
                _TOP[file] = _top_names(file)
            if node.attr not in _TOP[file]:
                out.append(f"{node.lineno}: {node.value.id}.{node.attr} does not exist")
    return out


def undocumented(tree: ast.Module) -> list[str]:
    """Functions, methods and classes (nested ones too) that have no docstring."""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not ast.get_docstring(node):
            out.append(f"{node.lineno}: no docstring on {node.name}")
    return sorted(out, key=lambda s: int(s.split(":")[0]))


def main() -> int:
    """Check every Python file under FOLDERS; print the findings; return the exit code."""
    problems = 0
    for folder in FOLDERS:
        for path in sorted((ROOT / folder).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            except SyntaxError as exc:
                print(f"{rel}:{exc.lineno}: does not compile: {exc.msg}")
                problems += 1
                continue
            findings = unused_imports(tree) + undefined_names(tree) + missing_attributes(tree, path) + undocumented(tree)
            if not ast.get_docstring(tree):
                findings.insert(0, "1: no module docstring")
            for finding in findings:
                print(f"{rel}:{finding}")
            problems += len(findings)
    print(f"{problems} finding(s)" if problems else "ok: everything compiles, no unused imports, no undefined names, every function is documented")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
