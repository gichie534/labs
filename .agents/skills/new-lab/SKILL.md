---
name: new-lab
description: Create a new self-contained cloud-engineering lab from scratch in the labs repo. Checks for the latest available models and recommends the optimal model(s) and reasoning depth for the lab's complexity before scaffolding. Use when the user invokes /new-lab or asks to create, scaffold, or set up a new lab.
---

# Playbook: Create a new lab from scratch

Follow `labs/AGENTS.md` (and `labs/.kiro/steering/taskfile-conventions.md`) throughout.

## 0. Check Latest Models, Assess Complexity & Recommend First

Before writing any files:

1. **Check for model updates (`search_web`)**: Run a quick web search anchored to the current year/month (e.g. `"Google Antigravity" Gemini models lineup thinking tiers <YEAR>`) to check whether Google has released newer Gemini generations, model variants, or reasoning tiers since the baseline below (`Gemini 4`: `Helium`, `Hydrogen`, `Neon`, `Carbon`, plus `XHigh` thinking tiers and `Orchestrator` — last verified Dec 2026).
   - Map any newly released models onto the three execution roles (**Fast Worker**, **Balanced Workhorse**, **Heavy Architect**) based on their reasoning depth, latency, and token efficiency.
   - If `search_web` is unavailable, fall back to the baseline table below and say so briefly.
2. **Evaluate the requested lab's complexity** (estimated Terragrunt units, whether new `infrastructure-catalog` modules are needed, app/agent runtime complexity, cross-cloud or subtle IAM/networking mechanics) against the rubric below:

| Lab Tier | Typical Signals | Role Split & Baseline Model + Thinking Depth |
| :--- | :--- | :--- |
| **Tier 1 — Focused / Single-Concept** | 1–3 Terragrunt units, existing catalog modules only, minimal or no app (e.g. single IAM profile, basic ASG, simple webhook) | **Balanced Workhorse (Medium)** or **Fast Worker (High)** end-to-end — baseline: **Neon (Medium)** or **Helium (High)** *(fallback: **Hydrogen (High)**)* |
| **Tier 2 — Standard Vertical Slice** | 4–10 Terragrunt units with `dependency` + `mock_outputs`, Go/Python app, K8s/Helm/Argo CD or serverless wiring, standard IAM/WIF | **Balanced Workhorse (High)** end-to-end — baseline: **Neon (High)** or **Orchestrator (Neon)** *(pairs Neon planner + Helium executor)*; or **Heavy Architect / Carbon (Medium)** for architecture + ADR, then **Neon (High)** / **Helium (High)** for scaffolding & validation |
| **Tier 3 — Complex / Multi-Cloud / Platform** | 10+ units, cross-cloud (`aws-gcp/*`), multi-agent/ADK chains, custom MCP/guardrails, tricky routing/BGP/teardown ordering, or designing new `infrastructure-catalog` modules | **Heavy Architect (High)** (or **Neon (XHigh)**) for architecture, module contracts & ADRs → **Balanced Workhorse (High/Medium)** or **Orchestrator (Neon)** for unit/app scaffolding and `task validate`/`plan` loops — baseline: **Carbon (High)** → **Neon (High / Medium)** *(use **Fast Worker / Helium (High/Medium)** for fast multi-file scaffolding & repetitive boilerplate)* |

*(Do not recommend superseded legacy models such as **Argon** if stronger/faster peers cover the same role.)*

**How to respond on initial `/new-lab` invocation:**
1. State the estimated tier, why it lands there (1–2 sentences naming the key moving parts), and the concrete phase-by-phase model + reasoning depth recommendation—substituting any verified newer model that outperforms the baseline (and briefly mentioning what new release was detected, with an offer to update the baseline in this `SKILL.md`).
2. Ask for any missing inputs (**provider**, **short lab name**, **app stack**: `none` / `python` / `go`) and ask whether to proceed now (giving the user a chance to switch models first if desired).
3. Once the user confirms (or switches models and says to proceed), continue directly with Step 1 without repeating the recommendation.

## 1. Scaffold the folder (vertical slice)

Create `labs/<provider>/<name>/` (grouped by provider directly at the `labs/` repo root, e.g. `gcp/gke-cluster/`):

```text
root.hcl                    # this lab's root Terragrunt config: remote_state + provider generation
.terraform-version          # pinned Terraform version (read by tenv)
.terragrunt-version         # pinned Terragrunt version (read by tenv)
infra/                      # Terragrunt units
docs/adr/0001-context.md    # first decision record
README.md
Taskfile.yml
app/                        # only if the lab deploys an app (app/python or app/go)
deploy/                     # only if the app runs on k8s (manifests / Argo CD Application)
```

## 2. Wire infra to the modules repo

- For each piece of infrastructure, create a small Terragrunt unit under `infra/` (e.g. `infra/vpc/terragrunt.hcl`).
- Source each unit from the **modules repo by pinned tag**:

  ```hcl
  terraform {
    source = "git::https://github.com/gichie534/infrastructure-catalog.git//modules/<provider>/<module>?ref=vX.Y.Z"
  }

  inputs = {
    # ...
  }
  ```

- Compose units with `dependency` blocks (e.g. `cluster` consumes `vpc` outputs) rather than one large unit.
- If a needed module does not exist yet, record it as a TODO in the README and either reference a local path temporarily **or** implement it in `infrastructure-catalog` first. Never inline reusable module code into the lab.

## 3. Remote state

- Create the lab's `root.hcl` with the `remote_state` block + provider generation. Each `infra/` unit discovers it via `find_in_parent_folders("root.hcl")`. Do not redefine state config per unit.

## 4. App (if any)

- Put code under `app/python/...` or `app/go/...`, each with its own tests.
- For Python apps, always use **`uv`** (`pyproject.toml` + `uv.lock`, `uv sync`) and run every Python tool/script/test through `uv run ...` (never bare `python`/`python3` or `pip`).
- For k8s labs, put manifests / an Argo CD `Application` under `deploy/` and use GitOps — the cluster's Argo CD reconciles `deploy/`.

## 5. Automation

- Add `Taskfile.yml` per `labs/.kiro/steering/taskfile-conventions.md` (standard interface). It is self-contained and run from inside the lab folder — there is no root Taskfile to register with.
- Load the lab's runtime inputs from a `.env` file (committed `.env.example` template, gitignored `.env`) via a single top-level `dotenv: ['.env']`. Include an `init-env` task that seeds `.env` from `.env.example` (no-op if `.env` exists).

## 6. Documentation

- `README.md`: one-paragraph purpose, an architecture sketch, the exact `task` commands to stand it up and tear it down, and which module versions it pins.
- `docs/adr/0001-*.md`: record the first non-obvious decision (why this topology, why these modules).

## 7. Pin & verify

- Add/confirm `.terraform-version` and `.terragrunt-version` (read by tenv — a single version string each).
- Verify the dry path with no cloud cost, from inside the lab folder: `task fmt`, `task validate`, `task plan`.

## Acceptance criteria

- The lab folder is self-contained — everything it involves is visible inside it.
- All reusable infra is referenced from the modules repo by a pinned `?ref=` tag (no copied source).
- The standard Task interface works, run from inside the lab folder.
- `README.md` and at least one ADR exist.
