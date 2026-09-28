# TNI COI app

Insurance policy data platform for TNI: document extraction, review, canonical policy records, and COI workflows.

The product on this repository is FastAPI / Jinja / HTMX. Production runs on Railway today; the company plans to self-host it on its own private servers later. The Streamlit app is retired and no longer used.

## Branches

| Branch | Role | Deploy |
|---|---|---|
| `main` | Production product. Open PRs here. | Railway (`insurance-tni.up.railway.app`) |
| `legacy/streamlit` | Retired Streamlit prototype, kept for history only. | None |

GitHub Flow: short-lived `feat/` / `fix/` branches, PR into `main`. There is no `dev` or `staging` git branch.

## Docs

- [Documentation index](docs/README.md)
- [Deployment and recovery runbook](docs/OPERATIONS.md) and [environment variable reference](docs/CONFIGURATION.md)
- [Agent and architecture rules](AGENTS.md)
- Local tests and run commands: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
