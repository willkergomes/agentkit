"""Offline tests for tools/vendor.py and examples/simulate_routing.py."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import agentkit

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from tools.vendor import AVAILABLE_MODULES, vendor_modules


def _run_isolated_python(code: str, pythonpath: Path) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(pythonpath)
    return subprocess.run(
        [sys.executable, "-I", "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_vendor_single_module_structured_standalone(tmp_path: Path) -> None:
    dest = tmp_path / "out_single"
    manifest = vendor_modules(dest, ["structured"])
    vendored_root = dest / "agentkit"

    assert manifest["modules"] == ["structured"]
    assert (vendored_root / "VENDOR_MANIFEST.json").is_file()
    stored = json.loads((vendored_root / "VENDOR_MANIFEST.json").read_text(encoding="utf-8"))
    assert stored == manifest

    # Verify zero __pycache__ / .pyc / .pyo files copied.
    for path in vendored_root.rglob("*"):
        assert "__pycache__" not in path.parts
        assert path.suffix not in (".pyc", ".pyo")

    # Verify SHA-256 checksums match disk.
    for rel, expected_sha in manifest["files"].items():
        actual_sha = hashlib.sha256((vendored_root / rel).read_bytes()).hexdigest()
        assert actual_sha == expected_sha

    # Verify standalone import works in isolated subprocess, sibling absent.
    res = _run_isolated_python(
        (
            f"import sys; sys.path.insert(0, {str(dest)!r}); "
            "from agentkit.structured import StructuredPipeline, VerificationResult; "
            "assert StructuredPipeline is not None\n"
            "try:\n"
            "    import agentkit.budget\n"
            "    raise AssertionError('budget should not exist')\n"
            "except ModuleNotFoundError:\n"
            "    print('ISOLATED_OK')\n"
        ),
        pythonpath=dest,
    )
    assert res.returncode == 0, res.stderr
    assert "ISOLATED_OK" in res.stdout


def test_vendor_multiple_modules_budget_and_batch(tmp_path: Path) -> None:
    dest = tmp_path / "out_multi"
    manifest = vendor_modules(dest, ["batch", "budget"])
    assert manifest["modules"] == ["batch", "budget"]
    assert set(AVAILABLE_MODULES) >= set(manifest["modules"])

    res = _run_isolated_python(
        (
            f"import sys; sys.path.insert(0, {str(dest)!r}); "
            "import agentkit.budget, agentkit.batch\n"
            "try:\n"
            "    import agentkit.media\n"
            "    raise AssertionError('media should not exist')\n"
            "except ModuleNotFoundError:\n"
            "    print('MULTI_OK')\n"
        ),
        pythonpath=dest,
    )
    assert res.returncode == 0, res.stderr
    assert "MULTI_OK" in res.stdout


def test_vendor_safety_flags_and_unknown_module(tmp_path: Path) -> None:
    dest = tmp_path / "out_flags"

    # dry_run creates zero files.
    dry = vendor_modules(dest, ["media"], dry_run=True)
    assert dry["modules"] == ["media"]
    assert not (dest / "agentkit").exists()

    # Unknown module raises ValueError.
    with pytest.raises(ValueError, match="Unknown module"):
        vendor_modules(dest, ["nonexistent"])

    # Existing destination requires force=True.
    vendor_modules(dest, ["media"])
    with pytest.raises(FileExistsError):
        vendor_modules(dest, ["evals"])

    # force=True replaces cleanly.
    replaced = vendor_modules(dest, ["evals"], force=True)
    assert replaced["modules"] == ["evals"]
    assert not (dest / "agentkit" / "media").exists()
    assert (dest / "agentkit" / "evals").is_dir()


def test_simulate_routing_example_smoke() -> None:
    script = REPO_ROOT / "examples" / "simulate_routing.py"
    proc = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "Usage Report" in proc.stdout
    assert "input_ratio_ewma" in proc.stdout
    assert "paid-B-flash" in proc.stdout


def test_vendor_single_module_safety_standalone(tmp_path: Path) -> None:
    dest = tmp_path / "out_safety"
    manifest = vendor_modules(dest, ["safety"])
    assert manifest["modules"] == ["safety"]

    res = _run_isolated_python(
        (
            f"import sys; sys.path.insert(0, {str(dest)!r}); "
            "from agentkit.safety import InputGuard; "
            "assert InputGuard().inspect('hello').allowed is True\n"
            "try:\n"
            "    import agentkit.budget\n"
            "    raise AssertionError('budget should not exist')\n"
            "except ModuleNotFoundError:\n"
            "    print('SAFETY_ISOLATED_OK')\n"
        ),
        pythonpath=dest,
    )
    assert res.returncode == 0, res.stderr
    assert "SAFETY_ISOLATED_OK" in res.stdout


def test_vendor_v050_budget_safety_structured_standalone(tmp_path: Path) -> None:
    dest = tmp_path / "out_v050"
    manifest = vendor_modules(dest, ["budget", "safety", "structured"])
    assert manifest["modules"] == ["budget", "safety", "structured"]
    assert manifest["version"] == agentkit.__version__

    res = _run_isolated_python(
        (
            f"import sys; sys.path.insert(0, {str(dest)!r}); "
            "from agentkit.budget import RetrySamplingPolicy, TieredBudgetRouter; "
            "from agentkit.budget.providers import LlamaServerClient; "
            "from agentkit.safety import CodeAndEnvRedactor, sanitize_for_cloud; "
            "from agentkit.structured import ("
            "    strip_thinking_and_fences, strip_thinking_and_outer_fences"
            "); "
            "assert LlamaServerClient is not None\n"
            "assert RetrySamplingPolicy is not None\n"
            "assert TieredBudgetRouter is not None\n"
            "assert CodeAndEnvRedactor is not None\n"
            "assert sanitize_for_cloud('API_KEY=demo_secret').redactions_count == 1\n"
            "assert strip_thinking_and_fences('<think>x</think>```py\\nprint(1)\\n```') == 'print(1)'\n"
            "assert '```inner' in strip_thinking_and_outer_fences("
            "    '<think>x</think>```md\\n```inner\\nhi\\n```\\n```'"
            ")\n"
            "for absent in ('agentkit.batch', 'agentkit.media', 'agentkit.evals'):\n"
            "    try:\n"
            "        __import__(absent)\n"
            "        raise AssertionError(f'{absent} should not exist')\n"
            "    except ModuleNotFoundError:\n"
            "        pass\n"
            "print('V050_VENDOR_OK')\n"
        ),
        pythonpath=dest,
    )
    assert res.returncode == 0, res.stderr
    assert "V050_VENDOR_OK" in res.stdout


def test_vendor_single_module_prompts_standalone(tmp_path: Path) -> None:
    dest = tmp_path / "out_prompts"
    manifest = vendor_modules(dest, ["prompts"])
    assert manifest["modules"] == ["prompts"]
    assert manifest["version"] == agentkit.__version__

    res = _run_isolated_python(
        (
            f"import sys; sys.path.insert(0, {str(dest)!r}); "
            "from agentkit.prompts import ("
            "    InMemoryPromptRegistry, PersonaProfile, PromptCompiler, "
            "    SkillSelectionRequest, SkillSpec"
            "); "
            "reg = InMemoryPromptRegistry(); "
            "reg.register_persona(PersonaProfile(persona_id='p1', role='Bot', system_preamble='Hi')); "
            "reg.register_skill(SkillSpec(skill_id='s1', summary='S', instructions='Do it', keywords=('go',))); "
            "out = PromptCompiler(reg).compile(SkillSelectionRequest(persona_id='p1', user_input='go')); "
            "assert '## Skill: s1' in out.static_prefix\n"
            "for absent in ('agentkit.budget', 'agentkit.structured', 'agentkit.safety'):\n"
            "    try:\n"
            "        __import__(absent)\n"
            "        raise AssertionError(f'{absent} should not exist')\n"
            "    except ModuleNotFoundError:\n"
            "        pass\n"
            "print('PROMPTS_ISOLATED_OK')\n"
        ),
        pythonpath=dest,
    )
    assert res.returncode == 0, res.stderr
    assert "PROMPTS_ISOLATED_OK" in res.stdout
