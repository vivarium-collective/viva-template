"""The template's compose-api image (template/docker/) holds together.

What the image does is checked by building and running it (.github/workflows/compose-image-ci.yml). These are the
facts that check relies on and a reader cannot see from one file: the vendored runner is the file its record names, and
the Dockerfile installs and starts what docker/check-compose-image.sh expects.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shlex
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
DOCKER = HERE.parent / "template" / "docker"
CHECKER = HERE.parent / "template" / "scripts" / "check-workflow-freshness.py"


def _source() -> dict[str, str]:
    lines = (DOCKER / "runner.source").read_text().splitlines()
    return dict(line.split(": ", 1) for line in lines if ": " in line)


def test_the_vendored_runner_is_the_file_its_record_names():
    source = _source()
    assert source["repository"] == "biosimulations/compose-api"
    assert source["path"] == "compose_api/environments/runner.py"
    assert re.fullmatch(r"\d+\.\d+\.\d+", source["tag"]), source["tag"]
    assert hashlib.sha256((DOCKER / "runner.py").read_bytes()).hexdigest() == source["sha256"]


def test_the_image_installs_the_package_as_a_wheel_without_the_dashboard():
    dockerfile = (DOCKER / "compose.Dockerfile").read_text()
    # The command, not a comment.
    (sync,) = re.findall(r"^\s*(?:RUN |&& )(uv sync [^\n]*)$", dockerfile, flags=re.MULTILINE)
    flags = shlex.split(sync)
    # --no-default-groups: not the `workbench` group (the dashboard); --no-editable: process-bigraph's discovery,
    # which compose-api's runner uses, skips editable installs.
    assert {"--no-default-groups", "--no-editable"} <= set(flags), sync


def test_the_entrypoint_is_the_one_the_check_expects():
    dockerfile = (DOCKER / "compose.Dockerfile").read_text()
    (entrypoint,) = re.findall(r"^ENTRYPOINT (.+)$", dockerfile, flags=re.MULTILINE)
    check = (DOCKER / "check-compose-image.sh").read_text()
    expected = re.search(r"test \"\$entrypoint\" = '(.+?)'", check)
    assert expected is not None
    assert entrypoint.replace(" ", "") == expected.group(1)


def test_the_workflow_is_kept_in_sync_with_the_template():
    spec = importlib.util.spec_from_file_location("check_workflow_freshness", CHECKER)
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    assert "compose-image.yml" in checker.TEMPLATE_WORKFLOWS


def test_the_workflow_checks_out_catalog_submodules_as_build_and_push_does():
    # A Catalog install is a git submodule under external/ that pyproject.toml installs from its path: without it the
    # image's `uv sync` has nothing to build.
    workflows = HERE.parent / "template" / ".github" / "workflows"
    for name in ("compose-image.yml", "build-and-push.yml"):
        steps = yaml.safe_load((workflows / name).read_text())["jobs"]
        uses = [s for job in steps.values() for s in job["steps"] if s.get("uses", "").startswith("actions/checkout@")]
        (checkout,) = uses
        assert (checkout.get("with") or {}).get("submodules") == "recursive", name


def test_the_document_with_no_processes_has_an_emitter():
    # compose-api's runner writes a results file only when an emitter emitted, and the check requires one.
    check = (DOCKER / "check-compose-image.sh").read_text()
    body = re.search(r"no-processes\.pbg\" <<'PBG'\n(.*?)\nPBG\n", check, flags=re.DOTALL)
    assert body is not None
    state = json.loads(body.group(1))["state"]
    emitters = [v for v in state.values() if isinstance(v, dict) and v.get("address") == "local:RAMEmitter"]
    assert len(emitters) == 1 and emitters[0]["_type"] == "step", state


def test_the_check_runs_its_core_check_in_the_image():
    check = (DOCKER / "check-compose-image.sh").read_text()
    assert re.search(r'--entrypoint /opt/venv/bin/python "\$image" - .*\n\s*< "\$here/check_core\.py"', check)
    compile((DOCKER / "check_core.py").read_text(), "check_core.py", "exec")
