"""AstrBot plugin store ZIP packager for astrbot_plugin_asmr_companion (< 16 MiB).

Validates Python syntax, store compliance AST constraints (zero stdlib logging,
zero print(), zero __del__, zero blocking sync I/O inside async def, pure core
isolation), required release assets (including KU100 3D HRIR, CC0/tactile starter
stems, THIRD_PARTY_NOTICES.md, and pages/陪伴ASMR WebUI), and strict marketplace
archive size limit (< 16 MiB).
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
import zipfile
from pathlib import Path

PLUGIN_DIR_NAME = "astrbot_plugin_asmr_companion"
MAX_ZIP_BYTES = 16 * 1024 * 1024  # 16 MiB (AstrBot plugin marketplace hard cap)

EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".github",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        ".worktrees",
        "__pycache__",
        "build",
        "data",
        "dist",
        "node_modules",
        "tests",
        "tools",
    }
)
EXCLUDED_FILES = frozenset(
    {
        ".DS_Store",
        ".editorconfig",
        "AGENTS.md",
        "SECURITY.md",
        "Thumbs.db",
        "pytest.ini",
    }
)
EXCLUDED_SUFFIXES = frozenset({".pyc", ".pyo", ".pyd", ".log", ".tmp", ".bak", ".zip"})

REQUIRED_RELEASE_FILES = (
    "main.py",
    "metadata.yaml",
    "_conf_schema.json",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "logo.png",
    "requirements.txt",
    "asmr_companion/assets/ku100_hrir_3d_48k.npz",
    "asmr_companion/assets/cc0_soundscapes_manifest.json",
    "asmr_companion/assets/CC0_AUDIO_ATTRIBUTION.md",
    "skills/asmr-companion/SKILL.md",
    "pages/陪伴ASMR/index.html",
    "pages/陪伴ASMR/tokens.css",
    "pages/陪伴ASMR/styles.css",
    "pages/陪伴ASMR/catalog-ssot.js",
    "pages/陪伴ASMR/search-engine.js",
    "pages/陪伴ASMR/webaudio-hrtf.js",
    "pages/陪伴ASMR/app.js",
    "pages/陪伴ASMR/logo.png",
)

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


def _should_include(rel_path: Path) -> bool:
    for part in rel_path.parts[:-1]:
        if part in EXCLUDED_DIRS:
            return False
    name = rel_path.name
    if name in EXCLUDED_FILES or name.startswith(".git"):
        return False
    return rel_path.suffix.lower() not in EXCLUDED_SUFFIXES


def collect_release_files(repo_root: Path) -> list[Path]:
    """Return sorted repo-relative paths to include in the store ZIP."""
    files: list[Path] = []
    for path in sorted(repo_root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(repo_root)
        if _should_include(rel):
            files.append(rel)
    return files


def _find_blocking_calls_in_async(fn_node: ast.AsyncFunctionDef) -> list[str]:
    violations: list[str] = []

    def _visit(node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            return
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in _BLOCKING_BARE_CALLS:
                violations.append(f"L{node.lineno}:{func.id}()")
            elif isinstance(func, ast.Attribute):
                if (
                    isinstance(func.value, ast.Name)
                    and (func.value.id, func.attr) in _BLOCKING_ATTR_CALLS
                ):
                    violations.append(f"L{node.lineno}:{func.value.id}.{func.attr}()")
                elif func.attr in _BLOCKING_METHOD_NAMES:
                    violations.append(f"L{node.lineno}:.{func.attr}()")
        for child in ast.iter_child_nodes(node):
            _visit(child)

    for stmt in fn_node.body:
        _visit(stmt)
    return violations


def audit_python_compliance(repo_root: Path, rel_files: list[Path]) -> list[str]:
    """Audit all packaged Python files for syntax and cloud.astrbot.app AST compliance."""
    errors: list[str] = []
    for rel in rel_files:
        if rel.suffix != ".py":
            continue
        abs_path = repo_root / rel
        rel_posix = rel.as_posix()
        in_core = rel_posix.startswith("asmr_companion/core/")
        try:
            source = abs_path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=rel_posix)
        except (OSError, SyntaxError) as exc:
            errors.append(f"{rel_posix}: syntax/read error: {exc}")
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    root_mod = parts[0]
                    if root_mod == "logging":
                        errors.append(f"{rel_posix}:L{node.lineno} forbids import logging")
                    if in_core and (root_mod == "astrbot" or "astrbot_host" in parts):
                        errors.append(f"{rel_posix}:L{node.lineno} forbids astrbot/astrbot_host in core/")
            elif isinstance(node, ast.ImportFrom):
                mod_full = node.module or ""
                parts = mod_full.split(".") if mod_full else []
                root_mod = parts[0] if parts else ""
                if root_mod == "logging":
                    errors.append(f"{rel_posix}:L{node.lineno} forbids from logging import")
                if in_core and (root_mod == "astrbot" or "astrbot_host" in parts):
                    errors.append(f"{rel_posix}:L{node.lineno} forbids astrbot/astrbot_host in core/")
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "logging":
                errors.append(f"{rel_posix}:L{node.lineno} forbids logging.{node.attr}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                errors.append(f"{rel_posix}:L{node.lineno} forbids print()")
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "__del__":
                errors.append(f"{rel_posix}:L{node.lineno} forbids __del__")
            if isinstance(node, ast.AsyncFunctionDef):
                blocking = _find_blocking_calls_in_async(node)
                if blocking:
                    errors.append(
                        f"{rel_posix} async def {node.name} has blocking I/O: {blocking}"
                    )
    return errors


def build_release_zip(
    repo_root: Path,
    output_zip: Path,
    *,
    max_bytes: int = MAX_ZIP_BYTES,
    dry_run: bool = False,
) -> dict[str, object]:
    """Audit and package the store-ready plugin ZIP archive."""
    missing = [
        req for req in REQUIRED_RELEASE_FILES if not (repo_root / req).is_file()
    ]
    if missing:
        raise FileNotFoundError(f"Missing required release files: {missing}")

    rel_files = collect_release_files(repo_root)
    violations = audit_python_compliance(repo_root, rel_files)
    if violations:
        raise ValueError("Store AST compliance check failed:\n  " + "\n  ".join(violations))

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "file_count": len(rel_files),
            "files": [r.as_posix() for r in rel_files],
        }

    output_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(
        output_zip,
        mode="w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
    ) as zf:
        for rel in rel_files:
            arcname = f"{PLUGIN_DIR_NAME}/{rel.as_posix()}"
            zf.write(repo_root / rel, arcname=arcname)

    size_bytes = output_zip.stat().st_size
    if size_bytes >= max_bytes:
        output_zip.unlink(missing_ok=True)
        raise ValueError(
            f"Release ZIP exceeds size limit: {size_bytes} bytes >= {max_bytes} bytes"
        )

    return {
        "ok": True,
        "dry_run": False,
        "output": str(output_zip),
        "file_count": len(rel_files),
        "size_bytes": size_bytes,
        "max_bytes": max_bytes,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build store-compliant release ZIP for astrbot_plugin_asmr_companion (< 32 MiB)."
    )
    default_root = Path(__file__).resolve().parents[1]
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=default_root,
        help="Repository root directory.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=default_root / "dist" / f"{PLUGIN_DIR_NAME}.zip",
        help="Output ZIP file path.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run syntax & AST compliance audits without writing ZIP.",
    )
    args = parser.parse_args(argv)
    try:
        report = build_release_zip(args.repo_root, args.output, dry_run=args.dry_run)
    except Exception as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 1
    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
