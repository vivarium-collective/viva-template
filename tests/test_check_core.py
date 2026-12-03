"""template/docker/check_core.py, run as check-compose-image.sh runs it (``python - <distribution> <workspace.yaml>``,
the source on stdin) against packages really built and installed (wheels, by uv) beside a real process-bigraph, each
test in a virtual environment of its own, as the image installs them.

Needs uv and the network, so it is skipped without uv: .github/workflows/compose-image-ci.yml has both and runs it.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

CHECK = Path(__file__).resolve().parent.parent / "template" / "docker" / "check_core.py"
UV = shutil.which("uv")
pytestmark = pytest.mark.skipif(UV is None, reason="needs uv and the network (compose-image-ci.yml runs it)")

PROCESS = """
    from process_bigraph import Process


    class Doubling(Process):
        def inputs(self):
            return {"level": "float"}

        def outputs(self):
            return {"level": "float"}

        def update(self, state, interval=1.0):
            return {"level": state["level"]}
"""
CATALOG = "imports:\n  cat:\n    package: cat_pkg\n    path: external/cat\n"


def package(root, distribution, files, requires=("bigraph-schema",), extras=None, scripts=None, toml=()):
    """A project directory: hatchling, ``files`` under its import package, which also gets an empty __init__.py;
    ``toml``: more lines for pyproject.toml."""
    name = distribution.replace("-", "_")
    lines = [
        "[project]",
        f'name = "{distribution}"',
        'version = "0.1.0"',
        f"dependencies = {list(requires)!r}".replace("'", '"'),
    ]
    if extras:
        lines += ["[project.optional-dependencies]"] + [f"{k} = {v!r}".replace("'", '"') for k, v in extras.items()]
    if scripts:
        lines += ["[project.scripts]"] + [f'{k} = "{v}"' for k, v in scripts.items()]
    lines += [
        "[build-system]",
        'requires = ["hatchling"]',
        'build-backend = "hatchling.build"',
        "[tool.hatch.build.targets.wheel]",
        f'packages = ["{name}"]',
        *toml,
    ]
    project = root / distribution
    project.mkdir(parents=True)
    (project / "pyproject.toml").write_text("\n".join(lines) + "\n")
    for path, body in {"__init__.py": "", **files}.items():
        target = project / name / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(body))
    return project


def environment(tmp_path):
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "PYTHONPATH")}
    env["BIGRAPH_SCHEMA_CACHE_DIR"] = str(tmp_path / "cache")
    return env


@pytest.fixture(scope="module")
def pinned(tmp_path_factory):
    """process-bigraph and pyyaml with their dependencies, resolved once: each test installs exactly these."""
    folder = tmp_path_factory.mktemp("pinned")
    (folder / "requirements.in").write_text("process-bigraph\npyyaml\n")
    subprocess.run([UV, "pip", "compile", "-q", "--python-version", "3.13", str(folder / "requirements.in"),
                    "-o", str(folder / "requirements.txt")], check=True, env=environment(folder))
    return folder / "requirements.txt"


def run(tmp_path, pinned, projects, workspace_yaml=""):
    """(exit code, output lines) of the check for the distribution ws-pkg, ``projects`` installed as wheels with
    the pinned process-bigraph in a new virtual environment (the image's: a package's scripts are outside it)."""
    env = environment(tmp_path)
    venv = tmp_path / "venv"
    subprocess.run([UV, "venv", "-q", "--python", "3.13", str(venv)], check=True, env=env)
    python = str(venv / "bin" / "python")
    subprocess.run([UV, "pip", "install", "-q", "--python", python, "-r", str(pinned)], check=True, env=env)
    subprocess.run([UV, "pip", "install", "-q", "--no-deps", "--python", python, *map(str, projects)], check=True,
                   env=env)
    with CHECK.open() as source:  # cwd: nothing of this checkout is importable, as in the image
        result = subprocess.run([python, "-", "ws-pkg", workspace_yaml], stdin=source, capture_output=True,
                                text=True, env=env, cwd=tmp_path)
    lines = [line for line in (result.stdout + result.stderr).splitlines() if not line.startswith("skipping ")]
    return result.returncode, lines


def warnings(lines):
    return [line for line in lines if line.startswith("::warning::")]


def workspace(tmp_path, files=None, **kwargs):
    return package(tmp_path / "src", "ws-pkg", {"processes.py": PROCESS, **(files or {})}, **kwargs)


def test_a_workspace_whose_classes_are_all_discovered_passes_without_a_warning(tmp_path, pinned):
    ws = workspace(tmp_path, {
        "cli/__init__.py": "",
        "cli/__main__.py": "import typer\n\n\ndef main():\n    pass\n",
        "tests/__init__.py": "import not_installed_anywhere\n",
        "test_helpers.py": "import not_installed_anywhere\n",
    }, extras={"cli": ["typer"]}, scripts={"ws-cli": "ws_pkg.cli.__main__:main"})
    code, lines = run(tmp_path, pinned, [ws])
    assert code == 0, lines
    assert warnings(lines) == [], lines
    assert "no vivarium_workbench; package ws_pkg: 1 Process/Step classes, each in the core" in lines
    (note,) = [line for line in lines if line.startswith("ws_pkg.cli.__main__ ")]
    assert note.startswith("ws_pkg.cli.__main__ is not in the image: it is the command line (ws-cli)"), note
    assert not any("tests" in line or "test_helpers" in line for line in lines), lines  # skipped, as discovery does


def test_a_process_module_that_needs_an_extra_is_a_warning(tmp_path, pinned):
    ws = workspace(tmp_path, {"plotted.py": "import matplotlib.pyplot\n" + textwrap.dedent(PROCESS)},
                   extras={"dashboard": ["matplotlib"]})
    code, lines = run(tmp_path, pinned, [ws])
    assert code == 0, lines
    (warning,) = warnings(lines)
    assert warning.startswith("::warning::the image cannot import ws_pkg.plotted (ModuleNotFoundError"), warning
    assert warning.endswith("add what it imports to pyproject.toml's dependencies"), warning


def test_a_module_that_raises_at_import_is_a_warning_without_the_import_advice(tmp_path, pinned):
    ws = workspace(tmp_path, {"broken.py": "raise RuntimeError('boom')\n"})
    code, lines = run(tmp_path, pinned, [ws])
    assert code == 0, lines
    (warning,) = warnings(lines)
    assert "ws_pkg.broken (RuntimeError: boom)" in warning and "add what it imports" not in warning, warning


def test_a_class_discovery_does_not_see_fails_the_check(tmp_path, pinned):
    ws = workspace(tmp_path, requires=("process-bigraph",))  # discovery walks only what depends on bigraph-schema
    code, lines = run(tmp_path, pinned, [ws])
    assert code == 1, lines
    missing = "not in the image's process-bigraph core under their dotted names: ['ws_pkg.processes.Doubling']"
    assert lines[-1] == missing, lines


def test_a_package_that_does_not_import_fails_the_check(tmp_path, pinned):
    # Seen on 2026-12-02: spatio-flux's image passed with 0 classes, because its package's import failure (cobra's
    # libsbml needed a system library the image lacked) was only a warning.
    ws = workspace(tmp_path, {"__init__.py": "import not_installed_anywhere\n"})
    code, lines = run(tmp_path, pinned, [ws])
    assert code == 1, lines
    prefix = "the image cannot import the workspace's package, so none of its classes is in the core: ws_pkg ("
    assert lines[-1].startswith(prefix + "ModuleNotFoundError"), lines
    assert lines[-1].endswith("; add what it imports to pyproject.toml's dependencies)"), lines


def test_a_system_library_the_image_lacks_is_named_as_one(tmp_path, pinned):
    error = "libexpat.so.1: cannot open shared object file: No such file or directory"
    ws = workspace(tmp_path, {"__init__.py": f"raise ImportError({error!r})\n"})
    code, lines = run(tmp_path, pinned, [ws])
    assert code == 1, lines
    assert lines[-1].endswith(f"ws_pkg (ImportError: {error}; the image lacks a system library: install its Debian "
                              "package in docker/compose.Dockerfile's final stage)"), lines


def test_a_top_level_file_that_is_not_a_module_is_not_a_package(tmp_path, pinned):
    # viva-biofilm's build puts LICENSE at the top of site-packages, and packages_distributions() lists it.
    ws = workspace(tmp_path, toml=["[tool.hatch.build.targets.wheel.force-include]", '"LICENSE" = "LICENSE"'])
    (ws / "LICENSE").write_text("MIT\n")
    code, lines = run(tmp_path, pinned, [ws])
    assert code == 0, lines
    assert warnings(lines) == [], lines
    assert "no vivarium_workbench; package ws_pkg: 1 Process/Step classes, each in the core" in lines


def test_the_workbench_in_the_image_fails_the_check(tmp_path, pinned):
    workbench = package(tmp_path / "src", "vivarium-workbench", {}, requires=())
    code, lines = run(tmp_path, pinned, [workspace(tmp_path), workbench])
    assert code == 1, lines
    assert lines[-1].startswith("vivarium_workbench is in the image"), lines


def test_a_catalog_type_registered_only_in_its_build_core_is_a_warning(tmp_path, pinned):
    cat = package(tmp_path / "src", "cat-pkg", {
        "core.py": "def build_core(core):\n    core.register_type('cat_ratio', 'float')\n    return core\n"})
    code, lines = run(tmp_path, pinned, [workspace(tmp_path), cat], CATALOG)
    assert code == 0, lines
    (warning,) = warnings(lines)
    assert warning.startswith(
        "::warning::cat: cat_pkg.core.build_core registers types compose-api's runner does not have: ['cat_ratio']"
    ), lines


def test_a_catalog_type_registered_where_discovery_finds_it_is_not_a_warning(tmp_path, pinned):
    register = "def register_types(core):\n    core.register_type('cat_ratio', 'float')\n    return core\n"
    cat = package(tmp_path / "src", "cat-pkg", {"__init__.py": register})
    code, lines = run(tmp_path, pinned, [workspace(tmp_path), cat], CATALOG)
    assert code == 0, lines
    assert warnings(lines) == [], lines
    assert "cat: 0 Process/Step classes and every type cat_pkg.register_types registers, all in the core" in lines


def test_a_failing_catalog_registration_falls_back_as_the_generated_core_does(tmp_path, pinned):
    register = "def register_types(core):\n    core.register_type('cat_ratio', 'float')\n    return core\n"
    cat = package(tmp_path / "src", "cat-pkg", {
        "__init__.py": register, "core.py": "def build_core(core):\n    raise RuntimeError('no')\n"})
    code, lines = run(tmp_path, pinned, [workspace(tmp_path), cat], CATALOG)
    assert code == 0, lines
    assert warnings(lines) == [], lines
    assert "cat: 0 Process/Step classes and every type cat_pkg.register_types registers, all in the core" in lines


def test_a_catalog_registration_that_cannot_import_is_a_warning(tmp_path, pinned):
    core = "import matplotlib\n\n\ndef build_core(core):\n    return core\n"
    cat = package(tmp_path / "src", "cat-pkg", {"core.py": core})
    code, lines = run(tmp_path, pinned, [workspace(tmp_path), cat], CATALOG)
    assert code == 0, lines
    (warning,) = warnings(lines)
    assert warning.startswith("::warning::cat: its registration failed (cat_pkg.core (ModuleNotFoundError"), warning
    assert any(line.startswith("cat: cat_pkg.core is not in the image (ModuleNotFoundError") for line in lines), lines


def test_a_catalog_class_discovery_does_not_see_is_a_warning(tmp_path, pinned):
    cat = package(tmp_path / "src", "cat-pkg", {"processes.py": PROCESS}, requires=("process-bigraph",))
    code, lines = run(tmp_path, pinned, [workspace(tmp_path), cat], CATALOG)
    assert code == 0, lines
    (warning,) = warnings(lines)
    assert warning.startswith(
        "::warning::cat: Process/Step classes not in compose-api's core: ['cat_pkg.processes.Doubling']"), warning


def test_a_catalog_module_the_image_does_not_have_is_a_warning(tmp_path, pinned):
    code, lines = run(tmp_path, pinned, [workspace(tmp_path)], CATALOG)
    assert code == 0, lines
    (warning,) = warnings(lines)
    assert warning.startswith("::warning::cat: the image cannot import cat_pkg (ModuleNotFoundError"), warning
