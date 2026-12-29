"""Development check for the Python code: reports what a reviewer should not have to find by hand.

Run from the repo root:  python tools/check_py.py

  - files that do not compile
  - imported names a module never uses
  - functions, methods and classes without a docstring (every one should say
    what it is for; see the house rule "code for humans" in tools/README.md)

Exit code 1 when anything is reported. Uses only the standard library, so it
runs without the app's dependencies installed.
"""
import ast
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
            findings = unused_imports(tree) + undocumented(tree)
            if not ast.get_docstring(tree):
                findings.insert(0, "1: no module docstring")
            for finding in findings:
                print(f"{rel}:{finding}")
            problems += len(findings)
    print(f"{problems} finding(s)" if problems else "ok: everything compiles, no unused imports, every function is documented")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
