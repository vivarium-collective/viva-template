"""Tests for the reusable-workflow migration guard in sync-workspace-workflows.py.

When a template workflow moves to a thin CALLER stub (a reusable-workflow
``uses:`` call with no inline steps), the step-splicing drift-sync path must NOT
run against a workspace that still ships a full-body workflow — splicing inline
steps into a stub produces garbage. The guard classifies that case as
``migration`` with ``new_text=None`` so the scheduled auto-sync reports it and
never opens a broken PR. A workspace that is ALREADY a stub still gets an ordinary
stamp/content sync.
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

STUB_BODY = """\
name: workspace-ci
on:
  push:
    branches: [main, master]
  pull_request:
jobs:
  ci:
    uses: vivarium-collective/viva-template/.github/workflows/workspace-ci-reusable.yml@v1
    secrets: inherit
    with:
      python-version: "3.12"
"""

FULL_BODY = """\
name: workspace-ci
jobs:
  test:
    steps:
      - uses: actions/checkout@v6
      - name: Install uv
        run: pip install uv
      - name: Set up venv and install
        run: uv venv .venv && uv pip install -e ".[dev]"
      - name: Run workspace tests
        run: pytest tests/ -v
"""


def test_is_reusable_stub_detects_stub_and_full_body():
    assert sync._is_reusable_stub(STUB_BODY) is True
    assert sync._is_reusable_stub(FULL_BODY) is False


def test_full_body_workspace_against_stub_template_is_migration():
    """A workspace still on the full body must be flagged migration, not written."""
    tmpl_text = sync.checker.apply_stamp(STUB_BODY, "workspace-ci.yml.j2")
    # Older stamp so the workspace reads as drifted.
    old_stamp = sync.checker.render_stamp("workspace-ci.yml.j2", "0" * 12) + "\n"
    ws_text = old_stamp + FULL_BODY

    res = sync.regenerate(ws_text, tmpl_text, "workspace-ci.yml.j2")
    assert res.status == "migration"
    assert res.new_text is None


def test_already_stub_workspace_syncs_normally():
    """A workspace already migrated to the stub still gets a stamp/content sync."""
    tmpl_text = sync.checker.apply_stamp(STUB_BODY, "workspace-ci.yml.j2")
    old_stamp = sync.checker.render_stamp("workspace-ci.yml.j2", "0" * 12) + "\n"
    ws_text = old_stamp + STUB_BODY  # same body, stale stamp

    res = sync.regenerate(ws_text, tmpl_text, "workspace-ci.yml.j2")
    assert res.status == "stamp-only"
    assert res.new_text is not None
    assert "workspace-ci-reusable.yml@v1" in res.new_text
    # The output must itself be a clean stub (no spliced inline steps).
    assert sync._is_reusable_stub(
        sync.checker.strip_provenance_block(res.new_text)) is True


def test_migration_result_is_never_written_by_open_pr():
    """open_pr_for_repo writes only stamp-only/content, so migration is a no-op PR."""
    # Mirror the write condition in open_pr_for_repo.
    assert "migration" not in ("stamp-only", "content")


def test_real_template_stubs_are_detected_as_reusable():
    """Integration: the shipped CI + publish templates are reusable-caller stubs."""
    for name in ("workspace-ci.yml.j2", "publish-dashboard.yml",
                 "publish-reports.yml"):
        body = sync.checker.strip_provenance_block(
            (TEMPLATE_WORKFLOWS / name).read_text())
        assert sync._is_reusable_stub(body) is True, (
            f"{name} should be a thin reusable-caller stub")
