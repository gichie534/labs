# Cloud Engineering Labs — Agent Guidelines

This repository (`labs/`) is a personal cloud-engineering **study and practice lab**. Each lab is a self-contained, reproducible, version-pinned vertical slice that provisions real infrastructure and (where relevant) deploys a sample application.

## Two-Repository Model & Engineering Principles

- **Modules repo (`gichie534/infrastructure-catalog`)**: Reusable, versioned Terraform modules released via semantic git tags (`vMAJOR.MINOR.PATCH`). This is the **only** place reusable infra lives.
- **Labs repo (this repo)**: Self-contained practice examples. Labs **consume** modules by a pinned `?ref=vX.Y.Z` git tag; they **never** copy module source inline.
- **High cohesion, low coupling**: A lab owns everything specific to it. Anything reused by a second lab is promoted to the modules repo (rule of three).
- A local relative path is acceptable **only** while actively iterating on a not-yet-released module; switch to a pinned `?ref=` tag before a lab is considered done.

## Repository Layout & Naming

```text
<provider>/                 # provider grouping directory (e.g. aws, gcp, aws-gcp)
  <name>/                   # one self-contained lab (lowercase, hyphenated)
    root.hcl                # lab's root Terragrunt config: remote_state + provider generation
    .terraform-version      # pinned Terraform version (read by tenv)
    .terragrunt-version     # pinned Terragrunt version (read by tenv)
    infra/                  # Terragrunt units composing modules from infrastructure-catalog
    app/                    # sample application (app/python or app/go) — only if needed
    deploy/                 # k8s manifests / GitOps (Argo CD Application) — only when relevant
    docs/adr/               # architecture decision records (at least one ADR per lab)
    Taskfile.yml            # self-contained lab lifecycle (standard task interface)
    README.md               # purpose, architecture, task commands, pinned module versions
```

- **No `labs/` wrapper inside the repo**, no shared root `root.hcl`, and **no root `Taskfile.yml`**. Each lab is standalone and run from inside its folder (`cd <provider>/<name> && task <name>`).
- Split `infra/` into small Terragrunt units (`vpc/`, `cluster/`, etc.) wired with `dependency` blocks. Each unit discovers `root.hcl` via `find_in_parent_folders("root.hcl")` and never redefines `remote_state`.

## Technology Stack

- **IaC**: Terragrunt for composition, DRY config, remote state (S3 + DynamoDB on AWS; GCS on GCP), and provider generation. Plain Terraform resource definitions belong in `infrastructure-catalog`.
- **Cloud providers**: AWS and GCP.
- **Sample apps**: Python (`app/python/...`) and Go (`app/go/...`), each with their own tests.
  - **Python tooling (`uv` required)**: For any lab containing Python code, always manage dependencies and execute Python commands with **`uv`** (`pyproject.toml` + `uv.lock`, `uv sync`, `uv run pytest`, `uv run ruff`, `uv run python ...`). Never invoke bare `python`/`python3`, global `pip`, or borrow another lab's `.venv`.
- **Automation**: **Task** (`https://taskfile.dev`, `Taskfile.yml` schema `version: '3'`). Do not assume Make.
- **Version pinning**: `.terraform-version` and `.terragrunt-version` (single version string each, read by `tenv`), plus `?ref=vX.Y.Z` on module sources.

## Taskfile Conventions (when creating or editing `Taskfile.yml`)

- Standard tasks: `default` (`task --list`, `silent: true`), `init-env`, `fmt`, `validate`, `lint`, `plan`, `up`, `build`, `deploy`, `test`, `down` (omit `build`/`deploy` if no app).
- Point infra tasks at `dir: infra`. Only `up` and `deploy` create cloud resources; `fmt`, `validate`, and `plan` must stay cost-free.
- Load runtime inputs via **one top-level `dotenv: ['.env']`** (committed `.env.example`, gitignored `.env`). Never use per-task `dotenv:`. Include `init-env` to copy `.env.example` to `.env` if missing.
- For full examples and details, see `.kiro/steering/taskfile-conventions.md`.
