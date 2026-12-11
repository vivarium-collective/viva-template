"""Regression test for sync-workspace-workflows.py step-anchor placement.

A preserved uv-dependent step (e.g. "Ensure the publish CLI is present",
``uv pip install … @main``) must be spliced AFTER the dependency-install step,
where ``uv`` and the venv exist. A regression here spliced it at the top of
``steps:`` — before ``setup-uv`` — so publish failed with
``uv: command not found`` (exit 127) and the subdomain stayed dark. A
system-dependency step (apt-get/brew) must still go BEFORE the install so the
build can compile against the library.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "sync_workflows", ROOT / "scripts" / "sync-workspace-workflows.py")
sync = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync)

# A minimal publish-dashboard-shaped template body.
TEMPLATE_BODY = """\
jobs:
  publish:
    steps:
      - uses: actions/checkout@v4
        with:
          submodules: recursive
      - name: Install uv
        uses: astral-sh/setup-uv@v5
      - name: Set up Python
        run: uv python install 3.12.9
      - name: Install dependencies (incl. vivarium-workbench)
        run: uv sync --extra dev || uv sync
      - name: Build read-only workbench snapshot
        run: vivarium-workbench-publish --workspace .
"""

PUBLISH_CLI_STEP = """\
      - name: Ensure the publish CLI is present (latest dashboard main)
        run: uv pip install "vivarium-workbench @ git+https://example/vivarium-workbench.git@main"
"""

APT_STEP = """\
      - name: Install system deps
        run: sudo apt-get install -y libmpich12
"""


def _steps(body):
    return sync.iter_step_blocks(body)


def test_uv_dependent_block_anchors_after_install_dependencies():
    steps = _steps(TEMPLATE_BODY)
    names = [s.identity for s in steps]
    deps_idx = next(i for i, n in enumerate(names)
                    if "install dependencies" in n.lower())
    # non-system-dep → after the dependency install
    anchor = sync._anchor_index(steps, has_system_dep=False)
    assert anchor == deps_idx + 1


def test_system_dep_block_anchors_before_install():
    steps = _steps(TEMPLATE_BODY)
    names = [s.identity for s in steps]
    deps_idx = next(i for i, n in enumerate(names)
                    if "install dependencies" in n.lower())
    anchor = sync._anchor_index(steps, has_system_dep=True)
    assert anchor <= deps_idx


def test_end_to_end_preserved_cli_step_lands_after_setup_uv():
    """The whole regenerate path: a workspace whose only repo-local step is the
    uv-dependent publish-CLI step must come out with that step AFTER setup-uv and
    AFTER the dependency install — never before checkout."""
    stamp = sync.checker.render_stamp("publish-dashboard.yml", "deadbeef") + "\n"
    template_text = stamp + TEMPLATE_BODY
    # workspace file = an OLDER stamp (so it's seen as drifted) + the extra step
    old_stamp = sync.checker.render_stamp("publish-dashboard.yml", "0" * 12) + "\n"
    ws_body = TEMPLATE_BODY.replace(
        "      - name: Build read-only workbench snapshot\n",
        PUBLISH_CLI_STEP + "      - name: Build read-only workbench snapshot\n")
    ws_text = old_stamp + ws_body

    res = sync.regenerate(ws_text, template_text, "publish-dashboard.yml")
    out = res.new_text
    i_checkout = out.index("actions/checkout@v4")
    i_setup = out.index("astral-sh/setup-uv@v5")
    i_deps = out.index("uv sync --extra dev")
    i_cli = out.index("@main")
    assert i_setup < i_cli, "publish-CLI step must come AFTER setup-uv"
    assert i_deps < i_cli, "publish-CLI step must come AFTER install dependencies"
    assert i_checkout < i_cli, "publish-CLI step must not precede checkout"
