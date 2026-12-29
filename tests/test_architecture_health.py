"""Automated AST architecture governance and repository health tests."""

from __future__ import annotations

import ast
import sys
import tomllib
from pathlib import Path

import agentkit

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src" / "agentkit"
SUBPACKAGES: tuple[str, ...] = (
    "budget",
    "structured",
    "batch",
    "media",
    "evals",
    "safety",
    "prompts",
)
ALLOWED_OPTIONAL_IMPORTS: frozenset[str] = frozenset({"tiktoken", "pydantic", "tzdata"})
EXPLICIT_LINE_CAPS: dict[str, int] = {"src/agentkit/budget/ledger.py": 820}
DEFAULT_LINE_CAP = 500


def _resolve_relative_target(file_path: Path, level: int, module: str | None) -> list[str]:
    """Return dotted module parts resolved from a relative import inside src/agentkit."""
    rel_parts = list(file_path.relative_to(SRC_ROOT.parent).parts)
    # Strip filename to get current package parts, e.g. ["agentkit", "budget", "providers"].
    pkg_parts = rel_parts[:-1]
    ascend = level - 1
    if ascend > len(pkg_parts):
        return []
    base = pkg_parts[: len(pkg_parts) - ascend]
    if module:
        base.extend(module.split("."))
    return base


def _is_type_checking_if(node: ast.stmt) -> bool:
    if not isinstance(node, ast.If):
        return False
    test = node.test
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    return isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"


def _collect_imports(
    stmts: list[ast.stmt],
    *,
    is_top_level: bool,
    out: list[tuple[ast.Import | ast.ImportFrom, bool]],
) -> None:
    for stmt in stmts:
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            out.append((stmt, is_top_level))
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _collect_imports(stmt.body, is_top_level=False, out=out)
        elif isinstance(stmt, ast.ClassDef):
            _collect_imports(stmt.body, is_top_level=is_top_level, out=out)
        elif isinstance(stmt, ast.If):
            # TYPE_CHECKING blocks remain top-level for third-party enforcement.
            _collect_imports(stmt.body, is_top_level=is_top_level, out=out)
            _collect_imports(stmt.orelse, is_top_level=is_top_level, out=out)
        elif isinstance(stmt, ast.Try):
            _collect_imports(stmt.body, is_top_level=is_top_level, out=out)
            for handler in stmt.handlers:
                _collect_imports(handler.body, is_top_level=is_top_level, out=out)
            _collect_imports(stmt.orelse, is_top_level=is_top_level, out=out)
            _collect_imports(stmt.finalbody, is_top_level=is_top_level, out=out)
        elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)):
            _collect_imports(stmt.body, is_top_level=is_top_level, out=out)
            if hasattr(stmt, "orelse"):
                _collect_imports(stmt.orelse, is_top_level=is_top_level, out=out)


def test_zero_cross_subpackage_imports_via_ast() -> None:
    violations: list[str] = []
    subpkg_set = set(SUBPACKAGES)

    for subpkg in SUBPACKAGES:
        pkg_dir = SRC_ROOT / subpkg
        assert pkg_dir.is_dir(), f"Missing subpackage directory: {pkg_dir}"
        for py_file in sorted(pkg_dir.rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            rel = py_file.relative_to(REPO_ROOT).as_posix()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        parts = alias.name.split(".")
                        if (
                            len(parts) >= 2
                            and parts[0] == "agentkit"
                            and parts[1] in subpkg_set
                            and parts[1] != subpkg
                        ):
                            violations.append(f"{rel}:{node.lineno} imports {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    if node.level > 0:
                        target_parts = _resolve_relative_target(py_file, node.level, node.module)
                        if (
                            len(target_parts) >= 2
                            and target_parts[0] == "agentkit"
                            and target_parts[1] in subpkg_set
                            and target_parts[1] != subpkg
                        ):
                            violations.append(
                                f"{rel}:{node.lineno} relative import escapes to {'.'.join(target_parts)}"
                            )
                        elif (
                            len(target_parts) == 1
                            and target_parts[0] == "agentkit"
                            and any(a.name in subpkg_set and a.name != subpkg for a in node.names)
                        ):
                            names = ", ".join(a.name for a in node.names)
                            violations.append(
                                f"{rel}:{node.lineno} relative import pulls sibling ({names})"
                            )
                    elif node.module:
                        parts = node.module.split(".")
                        if (
                            len(parts) >= 2
                            and parts[0] == "agentkit"
                            and parts[1] in subpkg_set
                            and parts[1] != subpkg
                        ):
                            violations.append(f"{rel}:{node.lineno} imports from {node.module}")
                        elif parts == ["agentkit"] and any(
                            a.name in subpkg_set and a.name != subpkg for a in node.names
                        ):
                            names = ", ".join(a.name for a in node.names)
                            violations.append(
                                f"{rel}:{node.lineno} imports sibling from agentkit ({names})"
                            )

    assert not violations, "Cross-subpackage imports detected:\n" + "\n".join(violations)


def test_zero_third_party_imports_in_core_via_ast() -> None:
    allowed_top = sys.stdlib_module_names | {"agentkit"}
    allowed_lazy = allowed_top | ALLOWED_OPTIONAL_IMPORTS
    violations: list[str] = []

    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        rel = py_file.relative_to(REPO_ROOT).as_posix()
        collected: list[tuple[ast.Import | ast.ImportFrom, bool]] = []
        _collect_imports(tree.body, is_top_level=True, out=collected)

        for node, is_top in collected:
            allowed = allowed_top if is_top else allowed_lazy
            scope = "top-level" if is_top else "lazy"
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_mod = alias.name.split(".")[0]
                    if root_mod not in allowed:
                        violations.append(
                            f"{rel}:{node.lineno} ({scope}) imports forbidden module {root_mod!r}"
                        )
            elif node.level == 0 and node.module:
                root_mod = node.module.split(".")[0]
                if root_mod not in allowed:
                    violations.append(
                        f"{rel}:{node.lineno} ({scope}) imports forbidden module {root_mod!r}"
                    )

    assert not violations, "Third-party imports detected in core:\n" + "\n".join(violations)


def test_module_line_ceilings() -> None:
    violations: list[str] = []
    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        rel = py_file.relative_to(REPO_ROOT).as_posix()
        line_count = len(py_file.read_text(encoding="utf-8").splitlines())
        cap = EXPLICIT_LINE_CAPS.get(rel, DEFAULT_LINE_CAP)
        if line_count > cap:
            violations.append(f"{rel}: {line_count} lines exceeds cap {cap}")

    assert not violations, "Module line ceilings exceeded:\n" + "\n".join(violations)


def test_version_consistency_and_governance_docs() -> None:
    pyproject_data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject_data["project"]["version"] == agentkit.__version__

    required_docs = (
        REPO_ROOT / ".agents" / "ORCHESTRATOR_ARCHITECT.md",
        REPO_ROOT / ".agents" / "EXECUTOR.md",
        REPO_ROOT / "docs" / "SYNC_CONTEXT.md",
        REPO_ROOT / "docs" / "ARCHITECTURE_DECISIONS.md",
        REPO_ROOT / "LICENSE",
        REPO_ROOT / "CITATION.cff",
        REPO_ROOT / "specs" / "000-architecture-and-modules.md",
        REPO_ROOT / "specs" / "001-budget-spec.md",
        REPO_ROOT / "specs" / "002-structured-spec.md",
        REPO_ROOT / "specs" / "003-safety-spec.md",
        REPO_ROOT / "specs" / "004-batch-media-evals-spec.md",
        REPO_ROOT / "specs" / "005-prompts-spec.md",
    )
    for doc in required_docs:
        assert doc.is_file() and doc.read_text(encoding="utf-8").strip(), (
            f"Missing or empty governance/spec file: {doc}"
        )

    agents_md = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert ".agents/" in agents_md
    assert "docs/SYNC_CONTEXT.md" in agents_md
    assert "specs/" in agents_md
