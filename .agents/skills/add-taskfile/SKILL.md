---
name: add-taskfile
description: Add a standard Taskfile.yml to an existing lab in the labs repo. Use when the user invokes /add-taskfile or asks to add a Taskfile to a lab.
---

# Playbook: Add a Taskfile to an existing lab

Use while working in a lab folder (`labs/<provider>/<name>`). Follow `labs/.kiro/steering/taskfile-conventions.md` for the standard interface.

## Steps

1. **Confirm the lab path** (e.g. `aws/secure-vpc`, a `<provider>/<name>` folder at the `labs/` repo root).
   Inspect its `infra/`, and whether it has an `app/` and/or `deploy/` — this decides whether `build` and `deploy` tasks are needed.
2. **Create `<lab>/Taskfile.yml`** with the standard interface (`default, init-env, fmt, validate, lint, plan, up, build, deploy, test, down`), omitting `build`/`deploy` if the lab has no app.
   - Point infra tasks at `dir: infra`.
   - Add `vars:` for region, image name, cluster name as needed.
   - Wire `deps:` where one task requires another (e.g. `deploy` deps on `build`).
   - Load runtime inputs from a `.env` file via a single **top-level `dotenv: ['.env']`** (committed `.env.example`, gitignored `.env`) — it applies to every task regardless of `dir:`. Include an `init-env` task that seeds `.env` from `.env.example` (no-op if `.env` exists).
3. **Pin tools** — if missing, add `.terraform-version` and `.terragrunt-version` to the lab (read by tenv — a single version string each).
4. **Smoke-test cost-free** — from inside the lab folder, run `task fmt`, `task validate`, `task plan`. Do not run `up`/`deploy` as part of verification.
5. **Update the lab's `README.md`** with the available `task` commands.

## Acceptance

- `task --list` inside the lab folder shows the standard tasks.
- `task validate` passes.
- No reusable module source was copied into the lab — modules are still referenced by pinned tag.
