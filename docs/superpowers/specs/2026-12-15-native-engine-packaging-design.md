# Native-engine packaging contract

**Date:** 2026-12-15
**Status:** accepted — implemented (2026-12-15)
**Scope:** viva ecosystem — simulator-wrapper packages, viva-template, workspace publish/report CI.

## Intent / the why

Some viva simulator wrappers bridge **compiled engines** (e.g. `pymem3dg`) that
(a) ship no binary wheels and (b) need system libraries to build from source
(e.g. `netcdf`, `netcdf-cxx4`). When such an engine is a **base dependency** of
its wrapper, *every* consumer is forced to compile it and install system libs —
including the read-only publish/report CI and every workspace scaffolded from
viva-template, none of which ever run the simulation.

This actually happened: the viva-showcase "Publish investigation reports" job
failed at `uv sync` because `viva-mem3dg` (pinned at an old tag) pulled
`pymem3dg==0.0.7` as a base dep; `pymem3dg` is sdist-only and its CMake build
could not find `netcdf` / `netcdf-cxx4` on the runner. The wrapper and the
report snapshot needed none of that.

**Goal:** make native-engine projects easy to include in the ecosystem *without*
forcing their build cost (or system-dep footprint) onto anyone who is not
actually running the engine.

## Goals

- Wrapping a native engine, importing the wrapper, and the read-only
  publish/report path all work with **nothing compiled** and **no system libs**.
- Running the engine is a deliberate, opt-in act, provisioned where it is cheap
  to do so.
- New native wrappers inherit the correct packaging automatically, by lint, not
  by rediscovering the lesson.

## Non-goals / anti-goals

- **Anti-goal:** adding a system-dep (apt) install step to the template's shared
  publish/CI workflows. That would burden every workspace to serve the few that
  wrap a native engine — the exact outcome this design exists to prevent.
- Not changing how pure-Python or already-wheel-shipping engines (readdy,
  lammps) are packaged — they already install clean.
- Not a general plugin/distribution redesign; this is specifically about the
  compiled-engine dependency boundary.

## Background — what the ecosystem does today

- `pymem3dg` **0.0.7** is the only release and is **sdist-only** (no wheels), so
  it always source-builds and always needs `netcdf` / `netcdf-cxx4`.
- `readdy` and `lammps` **ship binary wheels** on PyPI, so they resolve and
  install with no system deps — which is why they never hit this.
- `viva-mem3dg` **main** already solved the boundary: `pymem3dg` moved out of
  base deps into an opt-in **`[engine]`** extra, and `pbg_mem3dg` imports it
  **lazily inside Process methods**, so the package + the read-only publish
  snapshot work on a base install. Its `pyproject.toml` documents the rationale.

So the correct pattern already exists in one package. This design promotes it
from one package's lesson to an **ecosystem contract**, and adds enforcement.

## The contract (required of every native-engine wrapper)

1. The compiled engine goes in an **opt-in `[engine]` extra**, never base
   dependencies.
2. The wrapper **imports the engine lazily** (inside Process/Step methods), so
   `import pbg_<x>` and the read-only publish snapshot work without it.
3. **Publish / report / scaffolding CI installs base only** (`uv sync` /
   `pip install .`), **never** `.[engine]`.
4. **Running** the sim installs `viva-<x>[engine]` in an environment provisioned
   with the engine's system deps.
5. Wrappers are **pinned to released tags**, and a tag is cut when a
   contract-compliant version lands, so workspaces never carry floating revs.

## Runtime provisioning — the approach (decided)

A combination, tiered by preference:

- **North star — wheels-first.** Native engines should ship binary wheels via
  `cibuildwheel`, as readdy/lammps already do, so nothing source-builds even when
  `[engine]` is installed. For `pymem3dg` specifically: help upstream publish
  wheels, or build and host our own wheel.
- **Near-term default — per-wrapper system-dep manifest.** Each native wrapper
  declares its system requirements in a small, machine-readable block, e.g.

  ```toml
  [tool.viva.engine]
  # consumed ONLY by environments that opt into running the engine
  system_apt = ["libnetcdf-dev", "libnetcdf-c++4-dev"]
  ```

  Only the run / remote-run path reads this and installs the libs; the publish
  path and viva-template users never see it.
- **Escape hatch — conda/pixi** for engines whose system libs are painful and
  that cannot ship wheels.

## Enforcement (so new wrappers inherit the contract)

Add checks to `template/scripts/lint-workspace.py` (and the ecosystem lint) that
fail a wrapper when:

- a known-native / sdist-only dependency sits in **base deps** (belongs in
  `[engine]`), or
- the wrapper package has a **module-top-level `import <engine>`** (should be
  lazy), or
- a native engine is used but the **`[engine]` extra and `[tool.viva.engine]`
  manifest are missing**.

Plus a workflow-convention check: publish/report jobs install base, never
`.[engine]`.

## Resolved implementation decisions

- **`[tool.viva.engine]` schema:** `extra` (the optional-dependencies group that
  installs the engine) + `system_apt` / `system_brew` / `conda` (OS packages, by
  manager) + `notes`. Read by
  `viva_superpowers.package_audit.read_engine_manifest`. Worked example:
  `viva-mem3dg` 0.1.3.
- **Lint detection:** an explicit allowlist, `SDIST_ONLY_ENGINES` (currently
  `{"pymem3dg"}`), not a heuristic — engines that already ship wheels
  (readdy / lammps) are deliberately not listed, so they stay fine as base deps.
- **wheels-first for `pymem3dg`:** still open (north star) — upstream wheels or a
  hosted wheel index; tracked as follow-up, not blocking the contract.

## Rollout — done

1. ✅ Design doc landed (this file; #133).
2. ✅ Lint enforcement in `viva_superpowers/package_audit.py` — WARN on a
   wheel-less native engine in base deps, on a module-level engine import, and on
   a missing `[tool.viva.engine]` manifest (viva-superpowers #456, #457).
3. ✅ Native-wrapper audit: ecosystem already compliant — `viva-mem3dg` uses the
   `[engine]` extra (released as **0.1.2**, manifest added in **0.1.3**);
   `readdy` / `lammps` ship wheels; `viva-medyan` provisions MEDYAN as an external
   binary (no PyPI engine dep). `viva-showcase` repinned to the `0.1.2` tag (#16).
4. ✅ `[tool.viva.engine]` manifest schema defined and the `run` / `remote-run`
   skills wired to consult it (viva-mem3dg #13; viva-superpowers #457).

**Open follow-up:** the wheels-first north star for `pymem3dg` (remove the source
build entirely).

## Immediate instances already fixed (viva-showcase)

- #13 — repoint `viva-grammar` so `bigraph-schema` resolves to ≥1.9.1
  (unrelated, but blocked resolution before this surfaced).
- #14 — repoint `viva-mem3dg` to its contract-compliant main so `pymem3dg`
  stays opt-in; publish install no longer source-builds it.
- #15 — vendor the missing report-generation scripts (a separate
  template-sync drift surfaced while verifying).

After all three, the showcase reports workflow runs green end-to-end and
`mem3dg.html` publishes **with the engine not installed** — the contract working
in practice.

## Related finding — per-workspace script vendoring

The showcase was missing its entire `scripts/` directory while its generated
workflows drive those scripts. Workspaces vendor copies of template scripts,
which drifts. Out of scope here, but worth a follow-up: ship these scripts via an
installed CLI (one source of truth) instead of per-workspace copies.
