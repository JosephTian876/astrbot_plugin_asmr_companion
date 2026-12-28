"""AST-enforced AstrBot store compliance & clean-room architecture checks.

Strictly enforces:
- ZERO `import logging` / `from logging import ...` / `logging.*` anywhere in plugin code
- ZERO `print()` calls anywhere in plugin code
- ZERO `__del__` destructors anywhere in plugin code
- ZERO `astrbot` imports anywhere under `asmr_companion/core/`
- ZERO blocking sync file/SQLite/Pillow/subprocess/sleep I/O directly inside `async def`
- MIT LICENSE and exact icon asset presence
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_ROOT = REPO_ROOT / "asmr_companion"
CORE_ROOT = PKG_ROOT / "core"

_BLOCKING_BARE_CALLS = frozenset({"open"})
_BLOCKING_ATTR_CALLS: set[tuple[str, str]] = {
    ("sqlite3", "connect"),
    ("subprocess", "run"),
    ("subprocess", "Popen"),
    ("subprocess", "check_output"),
    ("subprocess", "check_call"),
    ("time", "sleep"),
    ("os", "makedirs"),
    ("os", "replace"),
    ("os", "remove"),
    ("os", "unlink"),
    ("os", "listdir"),
    ("os", "walk"),
    ("shutil", "copy"),
    ("shutil", "copy2"),
    ("shutil", "rmtree"),
    ("shutil", "move"),
    ("wave", "open"),
    ("Image", "open"),
    ("Image", "new"),
    ("np", "load"),
    ("np", "save"),
    ("tempfile", "mkdtemp"),
    ("tempfile", "mkstemp"),
}
_BLOCKING_METHOD_NAMES = frozenset(
    {
        "read_text",
        "write_text",
        "read_bytes",
        "write_bytes",
        "mkdir",
        "unlink",
        "rmdir",
        "is_file",
        "is_dir",
        "exists",
        "stat",
    }
)


def _iter_python_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def _find_blocking_calls_in_async_fn(fn_node: ast.AsyncFunctionDef) -> list[str]:
    """Inspect statements directly owned by an async def (excluding nested sync defs)."""
    violations: list[str] = []

    def _visit(node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            return
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in _BLOCKING_BARE_CALLS:
                violations.append(f"L{node.lineno}: {func.id}()")
            elif isinstance(func, ast.Attribute):
                if isinstance(func.value, ast.Name) and (func.value.id, func.attr) in _BLOCKING_ATTR_CALLS:
                    violations.append(f"L{node.lineno}: {func.value.id}.{func.attr}()")
                elif func.attr in _BLOCKING_METHOD_NAMES:
                    violations.append(f"L{node.lineno}: .{func.attr}()")
        for child in ast.iter_child_nodes(node):
            _visit(child)

    for stmt in fn_node.body:
        _visit(stmt)
    return violations


def test_zero_logging_print_del_and_pure_core_isolation() -> None:
    py_files = [REPO_ROOT / "main.py", *_iter_python_files(PKG_ROOT)]
    assert py_files, "Expected Python modules under main.py and asmr_companion/"

    for path in py_files:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        rel = path.relative_to(REPO_ROOT).as_posix()
        in_core = CORE_ROOT in path.parents

        for node in ast.walk(tree):
            # 1. ZERO stdlib logging imports & package-relative internal imports inside asmr_companion/
            in_pkg = PKG_ROOT in path.parents
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    root_mod = parts[0]
                    assert root_mod != "logging", f"{rel}:L{node.lineno} forbids import logging"
                    if in_pkg:
                        assert root_mod != "asmr_companion", (
                            f"{rel}:L{node.lineno} must use package-relative imports, not `import {alias.name}`"
                        )
                    if in_core:
                        assert root_mod != "astrbot" and "astrbot_host" not in parts, (
                            f"{rel}:L{node.lineno} forbids astrbot/astrbot_host import in core/"
                        )
            elif isinstance(node, ast.ImportFrom):
                mod_full = node.module or ""
                parts = mod_full.split(".") if mod_full else []
                mod = parts[0] if parts else ""
                assert mod != "logging", f"{rel}:L{node.lineno} forbids from logging import ..."
                if in_pkg and node.level == 0:
                    assert mod != "asmr_companion", (
                        f"{rel}:L{node.lineno} must use package-relative imports, not `from {mod_full} import ...`"
                    )
                if in_core:
                    assert mod != "astrbot" and "astrbot_host" not in parts, (
                        f"{rel}:L{node.lineno} forbids from astrbot/astrbot_host import ... in core/"
                    )

            # 2. ZERO logging.* attribute access & ZERO print()
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                assert node.value.id != "logging", f"{rel}:L{node.lineno} forbids logging.{node.attr}"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != "print", f"{rel}:L{node.lineno} forbids print()"

            # 3. ZERO __del__ destructors
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.name != "__del__", f"{rel}:L{node.lineno} forbids __del__"

            # 4. ZERO blocking sync I/O directly inside async def
            if isinstance(node, ast.AsyncFunctionDef):
                blocking = _find_blocking_calls_in_async_fn(node)
                assert not blocking, (
                    f"{rel} async def {node.name} contains direct blocking I/O: {blocking}"
                )


def test_mit_license_metadata_and_icon_present() -> None:
    license_text = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in license_text
    assert "JosephTian876" in license_text

    logo = REPO_ROOT / "logo.png"
    assert logo.is_file()
    header = logo.read_bytes()[:8]
    assert header == b"\x89PNG\r\n\x1a\n", "logo.png must be a valid PNG image"

    meta_text = (REPO_ROOT / "metadata.yaml").read_text(encoding="utf-8")
    assert "name: astrbot_plugin_asmr_companion" in meta_text
    assert "display_name: 陪伴ASMR" in meta_text
    assert "author: JosephTian876" in meta_text
