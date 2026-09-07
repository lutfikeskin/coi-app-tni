# TNI COI app

Insurance policy data platform for TNI: document extraction, review, canonical policy records, and COI workflows.

The product on this repository is FastAPI / Jinja / HTMX. Streamlit remains a frozen CCM deploy only.

## Branches

| Branch | Role | Deploy |
|---|---|---|
| `main` | Production product. Open PRs here. | Railway (`insurance-tni.up.railway.app`) |
| `legacy/streamlit` | Frozen Streamlit prototype. Hotfix only; no feature work. | Streamlit Cloud |

GitHub Flow: short-lived `feat/` / `fix/` branches, PR into `main`. There is no `dev` or `staging` git branch.

## Docs

- [Documentation index](docs/README.md)
- [Hosting handoff review and meeting checklist](docs/HOSTING_REVIEW.md)
- [Deployment and recovery runbook](docs/OPERATIONS.md)
- [Agent and architecture rules](AGENTS.md)
- Local tests and run commands: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
