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

- [Documentation index](docs/README.md)
- [Deployment and recovery runbook](docs/OPERATIONS.md) and [environment variable reference](docs/CONFIGURATION.md)
- [Agent and architecture rules](AGENTS.md)
- Local tests and run commands: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)

## Rust backend (migration)

Active work lives on branch `feat/rust-backend-migration` under `rust/`. Python remains the production backend; the Rust workspace is a strangler-fig port.

- Plan: [`docs/execplans/rust-backend-migration.md`](docs/execplans/rust-backend-migration.md)
- Crate map and local commands: [`rust/README.md`](rust/README.md)

```powershell
$env:Path = "$env:USERPROFILE\.cargo\bin;$env:Path"
cd rust
cargo test
cargo run -p tni-web
# Rust defaults to http://127.0.0.1:8081 so Python uvicorn can keep :8080
```
