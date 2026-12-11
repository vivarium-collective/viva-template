# Non-disruptive template propagation via reusable workflows — Design

**Date:** 2026-12-11
**Status:** Proposed (awaiting approval before implementation)
**Author:** blueprint session, co-designed with the vivaworkbench.org session
**Repo:** `vivarium-collective/viva-template`

## Intent & why

Every edit to a template workflow currently forces an **O(repos) fan-out of
sync PRs** across every scaffolded workspace, merged one-by-one, with
cross-session merge races. We paid this cost **three times in one week**
(#119 path-filter → #122 hub-guard → #123 bash-e fix) plus a merge race with a
peer session. Eran flagged it directly: make the propagation model *smoother,
more easily scalable, and less disruptive.*

This design removes the fan-out for shared CI/publish logic by moving that logic
into **reusable workflows** that each repo *calls* (one thin stub) instead of
*copying* (a full stamped body). After migration, a template logic change
propagates **automatically on merge** — no re-stamp, no sweep, no race.

## The current mechanic (what we are replacing)

Verified against `origin/main` @ `6f11583`:

- `template/.github/workflows/*` (5 managed files: `workspace-ci.yml.j2`,
  `publish-dashboard.yml`, `publish-reports.yml`, `build-and-push.yml`,
  `compose-image.yml`) are **copied verbatim** into each scaffolded repo, each
  carrying a provenance stamp: `# sha256: <canonical-hash-of-template-body>`.
- `template/scripts/check-workflow-freshness.py --check` runs as a **blocking**
  step inside each repo's `workspace-ci.yml` (lines 196–211). It fetches the
  upstream template@main, re-hashes it, and `exit 1`s if the repo's stamped hash
  differs — i.e. **any** template body edit turns every repo's CI red until
  re-synced.
- `scripts/sync-workspace-workflows.py` (run by `.github/workflows/workflow-sync.yml`)
  is the fan-out tool: it enumerates org repos carrying a stamped
  `workspace-ci.yml`, regenerates each drifted file (preserving repo-local
  `# >>> workspace-local >>>` blocks), and opens a `chore/sync-workflows` PR per
  repo. **N PRs per template change.**

The cost is structural: the shared logic physically lives in N places, and the
stamp makes staleness a blocking error.

## Goals

- A template logic change (CI or publish) propagates to all repos **without an
  O(repos) PR fan-out and without a blocking CI failure**.
- Repo-local customizations (simulator system-dep installs) still supported.
- The vivaworkbench.org hub contract is preserved exactly: a reachable bundle at
  the same `dashboard_url`, and the instant-refresh `repository_dispatch`.
- Rollout is controlled (we choose when a change goes live), not "every repo
  instantly runs `@main`".
- One **final** sweep converts repos to the new model; after it, sweeps end.

## Non-goals / anti-goals

- **Not** auto-merging anything (every PR is human-approved, per AGENTS.md).
- **Not** changing the hub's `build_registry.py` / `registry.yml` — confirmed by
  the vivaworkbench.org session that the hub has **no stake** in how repos
  reference their workflows (it reads only `ecosystem-index.json`,
  `dashboard_url`/bundle reachability, and `registry/*.yml`; it never opens a
  repo's `.github/workflows/*`).
- **Not** pinning each repo to an immutable SHA (that just re-creates per-repo
  version-bump churn). We use a moving major tag.
- **Anti-goal:** a model where an emergency fix to shared CI still requires
  touching 27 repos. If the design still has that property, it has failed.

## Constraints (verified)

1. **Dispatch wire must survive.** `publish-dashboard.yml` fires
   `repository_dispatch {"event_type":"publish"}` at
   `vivarium-collective/vivaworkbench` using `secrets.VIVAWORKBENCH_DISPATCH_TOKEN`
   (exact name — **not** `VIVARIUM_WORKBENCH_…`). The receiving
   `vivaworkbench/registry.yml` filters on `types: [publish]` (confirmed by the
   hub session). When publish logic moves into a `workflow_call` reusable
   workflow, the token must stay reachable in that context — the thin caller
   passes `secrets: inherit`. Degraded-not-broken fallback if a repo forgets:
   the directory still refreshes on the 3h cron.
2. **Repo-local blocks are real.** Some repos add system-dep steps
   (`apt-get install libnetcdf-dev` / `libmpich12`, Homebrew, etc.) via the
   `# >>> workspace-local >>>` block. The reusable workflow cannot accept
   arbitrary injected steps, so these become a typed **input**.
3. **First-party only.** The reusable workflows live in our own org, so
   referencing them by a moving tag (`@v1`) is acceptable; the usual
   "SHA-pin third-party actions" rule does not force per-repo SHA bumps here.
4. **python-version** is derived per-repo from `requires-python` today; it
   becomes a caller input.

## Approaches considered

| # | Approach | Verdict |
|---|---|---|
| 1 | **Reusable workflows + thin caller stub** | **Chosen (structural).** GitHub-native; eliminates copy-and-stamp for shared logic. |
| 2 | **Demote the freshness gate to a warning** | **Chosen (paired with 1).** The stub barely changes, so drift should never *block* a merge. |
| 3 | Semantic stamp (hash normalized behavior) | **Deprecated.** Once shared logic is upstream, the stamp guards only the tiny stub → near-zero win (hub session concurs). |
| 4 | Hub-fired single coordinated sweep | **Interim guardrail.** `workflow-sync.yml` already exists and `registry.yml` already listens on `repository_dispatch` — one fired sweep instead of N racing sessions, until 1 lands. |

Rejected outright: `uses: …@main` (zero rollout control); per-repo SHA pins
(re-creates churn); doing nothing / "just batch changes" (process-only, does not
remove the structural cost).

## The design

### 1. Reusable workflows in viva-template

Add, alongside the existing `template/.github/workflows/` sources, **callable**
workflows at the repo's own `.github/workflows/` (so GitHub resolves them for
`workflow_call`):

- `.github/workflows/workspace-ci-reusable.yml` — `on: workflow_call`, carrying
  the shared CI job (lint, uv install, freshness-as-warning, README checks,
  tests, render check).
- `.github/workflows/publish-dashboard-reusable.yml` — `on: workflow_call`,
  carrying the publish job **including** the "Notify the hub" dispatch step.

Inputs (caller-supplied, with sensible defaults):

```yaml
# workspace-ci-reusable.yml
on:
  workflow_call:
    inputs:
      python-version: { type: string, default: "3.12" }
      apt-packages:   { type: string, default: "" }   # replaces system-dep workspace-local blocks
      brew-packages:  { type: string, default: "" }
```

The reusable CI installs `inputs.apt-packages` (when non-empty) **before** the
venv/dependency install — reproducing the `_anchor_index` "system-dep before
install" rule the sync tool enforces today, but declaratively.

### 2. Thin caller stub per repo (what gets scaffolded)

`template/.github/workflows/workspace-ci.yml.j2` becomes:

```yaml
name: workspace-ci
on:
  push: { branches: [main, master] }
  pull_request:
concurrency:
  group: workspace-ci-${{ github.ref }}
  cancel-in-progress: true
jobs:
  ci:
    uses: vivarium-collective/viva-template/.github/workflows/workspace-ci-reusable.yml@v1
    secrets: inherit
    with:
      python-version: "{{ python_version }}"
      apt-packages: ""     # repos with system deps fill this in (their ONLY local edit)
```

`publish-dashboard.yml` becomes the analogous stub calling
`publish-dashboard-reusable.yml@v1` with `secrets: inherit`. Logic changes land
in the reusable workflow; the stub changes only when the **contract** (inputs)
changes — rare.

### 3. Ref strategy — a moving `v1` major tag

Repos pin `@v1`, a tag we move forward when a change is ready to roll out.
Propagation = **one tag move**, not N PRs. Breaking input changes get `@v2` and a
single opt-in sweep. Emergencies: move `v1` to the fix commit; every repo picks
it up on its next run.

### 4. Freshness gate → non-blocking (lever 2)

The stub keeps a lightweight stamp so genuine stub drift is *detectable*, but the
`check-workflow-freshness.py --check` step emits a `::warning::` instead of
`exit 1`. Drift never blocks a merge; it shows up in the (already-scheduled)
`workflow-drift-report.yml`.

### 5. Fold in the two known follow-ups

Because these ride the same migration (and cost nothing extra once logic is
upstream):

- **Hub-README guard coverage gap** — the blocking hub-README guard
  (`workspace-ci.yml.j2` lines 149–195) uses `gen_readme.hub_enabled('.')`, which
  reads `workspace.yaml`'s `hub:` key but misses repos that enable hub mode via
  the `VIVAWORKBENCH_PUBLIC` repo variable. In the reusable CI, pass
  `${{ vars.VIVAWORKBENCH_PUBLIC }}` into the guard so a variable-hub repo is
  covered. (Done standalone today, this would itself trigger a full sweep —
  exactly the disruption we are removing. Folding it in makes it free.)
- **simbio-class categorization** — not an action here; `kind: simulator` repos
  that are de-workspaced (menubar is doing viva-simbio now) drop out
  automatically because the sync set keys off a stamped `workspace-ci.yml`, not
  `workspace.yaml`. No change needed.

### 6. Fate of `sync-workspace-workflows.py`

It becomes the **one-time migrator**: for each repo, replace the full stamped
body with the thin caller stub, lifting any existing `# >>> workspace-local >>>`
system-dep step into the `apt-packages`/`brew-packages` input. After the final
conversion sweep it is retired (or kept only for the rare `@v2` opt-in). This is
the **last** sweep the ecosystem pays.

## Rollout plan (pilot-first)

1. **Build** the two reusable workflows + thin-stub templates in viva-template;
   update `check-workflow-freshness.py` to warn-not-fail; add tests.
2. **Pilot on 1–2 repos** (one plain workspace + one with a system-dep local
   block, e.g. a `libnetcdf`/`libmpich` repo) by converting them to stubs
   pinned `@<pilot-sha>`. **Validate end-to-end:** CI green, publish lands the
   same bundle at the same `dashboard_url`, and the `repository_dispatch` fires
   (directory refreshes). This proves the hub contract before any fan-out.
3. **Tag `v1`** at the validated commit; loop vivaworkbench.org for review of
   anything touching the dispatch path.
4. **Final conversion sweep** (the last one): migrator opens one stub-conversion
   PR per remaining repo. Fire it from a single place (the existing
   `workflow-sync.yml`, run once) — lever 4 — so sessions don't race.
5. Retire the per-repo copy-and-stamp machinery.

## Risks & mitigations

- **A repo forgets `secrets: inherit`** → instant-push dispatch silently
  no-ops; directory still refreshes on the 3h cron. The stub template ships
  `secrets: inherit` by default, so only a hand-edit loses it.
- **Moving `v1` breaks a repo** → one tag move affects all repos at once. Mitigate
  by validating on the pilot before moving `v1`, and keeping changes
  input-compatible (breaking = `v2`).
- **A repo has a non-dep custom step** (rare, not an apt/brew install) → keep the
  `# divergence:` escape hatch, or let the repo own a separate adjunct workflow.
  Survey during the pilot; the docstring's known cases are all system-dep.

## Cross-reference — complementary hub work

vivarium-workbench **#1980** (data-only bundles: bundles load the workbench JS
from the always-latest `/app/` shell) kills the *other* O(repos) churn —
republishing every workspace **bundle** when the **frontend** changes. This
design kills republish-every-**workflow**-on-**CI**-change churn. Different
mechanisms, same goal: a change to shared infra (frontend **or** CI) propagates
without an O(repos) fan-out.

## Open decision for approval

- **Scope of the first implementation PR:** reusable CI + publish together, or CI
  first (prove the pattern on the higher-churn file) then publish? Recommended:
  **both together** so one pilot validates the whole hub contract, but gated
  behind the pilot before any fan-out.
