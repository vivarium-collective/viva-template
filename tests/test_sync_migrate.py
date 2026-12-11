"""Tests for the one-time --migrate path in sync-workspace-workflows.py.

Migration converts a full-body workspace workflow into the thin @v1 reusable-
caller stub. It must: lift system-dep (apt/brew) preserved steps into the stub's
inputs; FLAG (never silently drop) a preserved step it cannot express as an input
(e.g. "Ensure the publish CLI"); and only auto-migrate a workspace whose stamp
matches the known last pre-stub template hash (so an older/edited body is left for
manual review, not blindly replaced).
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "sync_workflows", ROOT / "scripts" / "sync-workspace-workflows.py")
sync = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync)

TEMPLATE_WORKFLOWS = ROOT / "template" / ".github" / "workflows"
CI_STUB = (TEMPLATE_WORKFLOWS / "workspace-ci.yml.j2").read_text()
PUB_STUB = (TEMPLATE_WORKFLOWS / "publish-dashboard.yml").read_text()

# A full body with a system-dep workspace-local block.
FULL_CI_WITH_APT = """\
name: workspace-ci
jobs:
  test:
    steps:
      - uses: actions/checkout@v6
      # >>> workspace-local >>>
      # Repo-local CI steps preserved across viva-template syncs.
      - name: Install system deps
        run: sudo apt-get install -y libnetcdf-dev libmpich12
      # <<< workspace-local <<<
      - name: Install uv
        run: pip install uv
      - name: Run workspace tests
        run: pytest tests/ -v
"""

# A full body with a non-system-dep preserved step (inexpressible as an input).
FULL_PUB_WITH_CLI = """\
name: Publish read-only workbench
jobs:
  publish:
    steps:
      - uses: actions/checkout@v4
      # >>> workspace-local >>>
      - name: Ensure the publish CLI is present (latest dashboard main)
        run: uv pip install "vivarium-workbench @ git+https://x/wb.git@main"
      # <<< workspace-local <<<
      - name: Install dependencies
        run: uv sync --extra dev || uv sync
"""

FULL_CI_CLEAN = """\
name: workspace-ci
jobs:
  test:
    steps:
      - uses: actions/checkout@v6
      - name: Install uv
        run: pip install uv
      - name: Run workspace tests
        run: pytest tests/ -v
"""


def _stamped(body: str, template_name: str, sha: str) -> str:
    return sync.checker.render_stamp(template_name, sha) + "\n" + body


# --- unit helpers ----------------------------------------------------------

def test_extract_system_packages():
    apt, brew = sync._extract_system_packages(
        'run: sudo apt-get install -y libnetcdf-dev libmpich12')
    assert apt == ["libnetcdf-dev", "libmpich12"]
    assert brew == []
    apt2, brew2 = sync._extract_system_packages('run: brew install open-mpi hdf5')
    assert brew2 == ["open-mpi", "hdf5"] and apt2 == []


def test_local_block_steps_extracts_only_the_block():
    steps = sync._local_block_steps(FULL_CI_WITH_APT)
    ids = [s.identity for s in steps]
    assert ids == ["name:Install system deps"]  # checkout/uv/tests are NOT in the block


def test_set_stub_input_fills_and_missing_returns_none():
    out = sync._set_stub_input('    with:\n      apt-packages: ""\n',
                               "apt-packages", "libfoo")
    assert 'apt-packages: "libfoo"' in out
    assert sync._set_stub_input('with:\n  python-version: "3.12"\n',
                                "apt-packages", "x") is None


# --- migrate_workflow ------------------------------------------------------

def test_migrate_lifts_apt_into_stub_input():
    new_text, reason = sync.migrate_workflow(
        _stamped(FULL_CI_WITH_APT, "workspace-ci.yml.j2",
                 sync.PRESTUB_HASHES["workspace-ci.yml.j2"]),
        CI_STUB, "workspace-ci.yml.j2", python_version="3.12")
    assert reason is None
    assert 'apt-packages: "libnetcdf-dev libmpich12"' in new_text
    # result is itself a clean reusable stub (no inline steps spliced in)
    assert sync._is_reusable_stub(sync.checker.strip_provenance_block(new_text))


def test_migrate_flags_inexpressible_preserved_step():
    new_text, reason = sync.migrate_workflow(
        _stamped(FULL_PUB_WITH_CLI, "publish-dashboard.yml",
                 sync.PRESTUB_HASHES["publish-dashboard.yml"]),
        PUB_STUB, "publish-dashboard.yml")
    assert new_text is None
    assert "Ensure the publish CLI" in reason


def test_migrate_preserves_old_python_version():
    """The old workflow's python-version is carried forward verbatim, even when the
    caller would derive a lower one (pde-particle relies on CI running 3.12 for a
    `; python_version >= '3.12'` conditional dep)."""
    body = FULL_CI_CLEAN.replace(
        "    steps:\n",
        '    steps:\n      - uses: actions/setup-python@v6\n'
        '        with:\n          python-version: "3.12"\n')
    new_text, reason = sync.migrate_workflow(
        _stamped(body, "workspace-ci.yml.j2",
                 sync.PRESTUB_HASHES["workspace-ci.yml.j2"]),
        CI_STUB, "workspace-ci.yml.j2", python_version="3.11")
    assert reason is None
    assert 'python-version: "3.12"' in new_text
    assert 'python-version: "3.11"' not in new_text


def test_migrate_clean_body_produces_stub():
    new_text, reason = sync.migrate_workflow(
        _stamped(FULL_CI_CLEAN, "workspace-ci.yml.j2",
                 sync.PRESTUB_HASHES["workspace-ci.yml.j2"]),
        CI_STUB, "workspace-ci.yml.j2", python_version="3.11")
    assert reason is None
    assert 'python-version: "3.11"' in new_text


# --- _migrate_result classification ---------------------------------------

def test_result_already_stub_is_fresh():
    ws = _stamped(sync.checker.strip_provenance_block(CI_STUB).lstrip("\n"),
                  "workspace-ci.yml.j2", "whatever")
    res = sync._migrate_result(ws, CI_STUB, "workspace-ci.yml.j2", "3.12")
    assert res.status == "fresh"


def test_result_wrong_stamp_is_manual():
    ws = _stamped(FULL_CI_CLEAN, "workspace-ci.yml.j2", "0" * 64)
    res = sync._migrate_result(ws, CI_STUB, "workspace-ci.yml.j2", "3.12")
    assert res.status == "manual"
    assert "hand-edited" in res.detail


def test_result_standard_stamp_clean_is_migrate():
    ws = _stamped(FULL_CI_CLEAN, "workspace-ci.yml.j2",
                  sync.PRESTUB_HASHES["workspace-ci.yml.j2"])
    res = sync._migrate_result(ws, CI_STUB, "workspace-ci.yml.j2", "3.12")
    assert res.status == "migrate"
    assert res.new_text and sync._is_reusable_stub(
        sync.checker.strip_provenance_block(res.new_text))


def test_result_diverged_is_untouched():
    body = FULL_CI_CLEAN
    stamp = (sync.checker.render_stamp("workspace-ci.yml.j2",
                                       sync.PRESTUB_HASHES["workspace-ci.yml.j2"])
             .replace("# <<<", "# divergence: custom fork\n# <<<"))
    ws = stamp + "\n" + body
    res = sync._migrate_result(ws, CI_STUB, "workspace-ci.yml.j2", "3.12")
    assert res.status == "diverged"
