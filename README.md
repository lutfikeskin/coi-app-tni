# TNI COI app

Insurance policy data platform for TNI: document extraction, review, canonical policy records, and COI workflows.

The product on this repository is FastAPI / Jinja / HTMX. Production runs on Railway today; it's planned to self-host it on a private company server later. The Streamlit app is retired and no longer used.

## Branches

| Branch | Role | Deploy |
|---|---|---|
| `main` | Production product. Open PRs here. | Railway (`insurance-tni.up.railway.app`) |
| `legacy/streamlit` | Retired Streamlit prototype, kept for history only. | None |

GitHub Flow: short-lived `feat/` / `fix/` branches, PR into `main`. There is no `dev` or `staging` git branch.

## Docs

- [Deployment and recovery runbook](docs/OPERATIONS.md) and [environment variable reference](docs/CONFIGURATION.md)
- Workstation setup, browser and PostgreSQL tests: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
- Rules for changing the code are tests (`tests/test_repository_rules.py`, `tests/test_architecture_boundaries.py`) and `ruff.toml`; [AGENTS.md](AGENTS.md) holds only what no check catches
