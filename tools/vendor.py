"""Selective vendoring CLI to copy chosen agentkit subpackages into any standalone project."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

AVAILABLE_MODULES: tuple[str, ...] = (
    "budget",
    "structured",
    "batch",
    "media",
    "evals",
    "safety",
    "prompts",
)
_IGNORED_DIR_NAMES = frozenset({"__pycache__"})
_IGNORED_SUFFIXES = frozenset({".pyc", ".pyo"})
_VERSION_RE = re.compile(r'__version__\s*=\s*"([^"]+)"')


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65_536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_version(init_file: Path) -> str:
    if not init_file.exists():
        return "0.0.0"
    match = _VERSION_RE.search(init_file.read_text(encoding="utf-8"))
    return match.group(1) if match else "0.0.0"


def _normalize_modules(modules: Sequence[str]) -> list[str]:
    if not modules:
        raise ValueError("At least one module must be specified")
    expanded: list[str] = []
    for mod in modules:
        cleaned = mod.strip()
        if cleaned == "all":
            expanded.extend(AVAILABLE_MODULES)
        elif cleaned in AVAILABLE_MODULES:
            expanded.append(cleaned)
        else:
            allowed = ", ".join((*AVAILABLE_MODULES, "all"))
            raise ValueError(f"Unknown module {cleaned!r}. Expected one of: {allowed}")
    return sorted(set(expanded))


def _collect_files(src_root: Path, selected: list[str]) -> list[tuple[Path, str]]:
    pairs: list[tuple[Path, str]] = []
    init_path = src_root / "__init__.py"
    if not init_path.is_file():
        raise FileNotFoundError(f"Missing package root file: {init_path}")
    pairs.append((init_path, "__init__.py"))

    for mod in selected:
        mod_dir = src_root / mod
        if not mod_dir.is_dir():
            raise FileNotFoundError(f"Module directory not found: {mod_dir}")
        for path in sorted(p for p in mod_dir.rglob("*") if p.is_file()):
            if any(part in _IGNORED_DIR_NAMES for part in path.parts):
                continue
            if path.suffix.lower() in _IGNORED_SUFFIXES:
                continue
            rel = path.relative_to(src_root).as_posix()
            pairs.append((path, rel))

    pairs.sort(key=lambda item: item[1])
    return pairs


def vendor_modules(
    dest: Path,
    modules: Sequence[str],
    *,
    source_root: Path | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Copy agentkit.__init__ and selected subpackages into <dest>/agentkit/.

    Writes <dest>/agentkit/VENDOR_MANIFEST.json containing version, modules, and
    POSIX relative path -> SHA-256 mappings.
    """
    selected = _normalize_modules(modules)
    src_root = source_root or (Path(__file__).resolve().parent.parent / "src" / "agentkit")
    target_dir = Path(dest) / "agentkit"

    if target_dir.exists() and not force and not dry_run:
        raise FileExistsError(
            f"Destination already exists: {target_dir}. Pass --force to overwrite."
        )

    file_pairs = _collect_files(src_root, selected)
    manifest: dict[str, Any] = {
        "version": _read_version(src_root / "__init__.py"),
        "modules": selected,
        "files": {rel: _sha256_file(src) for src, rel in file_pairs},
    }

    if dry_run:
        return manifest

    if target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    for src, rel in file_pairs:
        out_path = target_dir / rel
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, out_path)

    manifest_path = target_dir / "VENDOR_MANIFEST.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Vendor selected agentkit subpackages into a standalone project."
    )
    parser.add_argument(
        "--dest",
        type=Path,
        required=True,
        help="Destination parent directory where <dest>/agentkit/ will be created.",
    )
    parser.add_argument(
        "--modules",
        nargs="+",
        required=True,
        help=f"Subpackages to vendor ({', '.join(AVAILABLE_MODULES)}, or 'all').",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite an existing <dest>/agentkit/ directory.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the manifest without writing any files.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        manifest = vendor_modules(
            dest=args.dest,
            modules=args.modules,
            force=args.force,
            dry_run=args.dry_run,
        )
    except (ValueError, FileExistsError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    action = "DRY RUN" if args.dry_run else "VENDORED"
    print(f"[{action}] agentkit v{manifest['version']} -> {args.dest / 'agentkit'}")
    print(f"Modules: {', '.join(manifest['modules'])}")
    print(f"Files ({len(manifest['files'])}):")
    for rel in manifest["files"]:
        print(f"  - {rel}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
