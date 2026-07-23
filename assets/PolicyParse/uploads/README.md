# Insurance Doc Intelligence

Insurance operations workspace for extracting policy data from PDFs, reviewing results, storing structured records, and generating Certificates of Insurance (COIs).

The repository currently contains:
- A production Streamlit application (`app.py`) with SQLite + SQLAlchemy.
- Extraction and COI modules under `modules/`.
- Service/domain logic under `core/`.
- Pytest test suite under `tests/`.

## Current Architecture (Implemented)

- **Primary runtime:** Streamlit multi-page app (`app.py`, `views/*`)
- **Database:** SQLite (`insurance_data.db`) via SQLAlchemy models in `core/database.py`
- **Migrations:** Alembic (`alembic/`)
- **Extraction engine:** Gemini-based pipeline (`modules/extraction/pipeline.py`)
- **COI generation:** PDF form fill + optional flattening (`modules/coi/generator.py`)

For deeper details, use the docs index: [`../../../docs/README.md`](../../../docs/README.md).

## Repository Layout

- `app.py` - Streamlit entrypoint and navigation
- `core/` - models, services, ontology, history, constants
- `views/` - Streamlit pages (`dashboard`, `process_policies`, `database_page`, `create_coi`)
- `modules/extraction/` - PDF extraction pipeline, schemas, prompts, PDF ops
- `modules/coi/` - COI PDF generator and field mapping
- `utils/` - helper utilities (vehicle typing, NAIC, export, text)
- `tests/` - pytest suite (search, extraction logic, COI bulk logic, accuracy harness)
- `data/` - template PDF and supporting data files
- `docs/` - full project documentation

## Prerequisites

- Python 3.9+ (Dockerfile uses 3.9-slim)
- Gemini API key (`GEMINI_API_KEY`) for extraction and NL query features

## Quickstart (Backend / Main App)

1. Install dependencies:
   - `pip install -r requirements.txt`
2. Set API key:
   - PowerShell: `$env:GEMINI_API_KEY="your_key"`
3. Run app:
   - `streamlit run app.py`
4. Open the local Streamlit URL shown in terminal.

## Configuration Overview

- `GEMINI_API_KEY`
  - Read from Streamlit session state, environment, or `st.secrets`.
- `DEFAULT_DAILY_BUDGET`
  - Daily extraction/query budget in `core/constants.py`.
- Database path
  - Default SQLite file: `insurance_data.db`.

Full configuration details: [`../../../docs/OPERATIONS.md`](../../../docs/OPERATIONS.md).

## Common Commands

### Python app and tests
- Run app: `streamlit run app.py`
- Run all tests: `pytest`
- Run specific test: `pytest tests/test_bulk_logic.py -v`

### Database migrations
- Apply migrations: `alembic upgrade head`
- Create migration: `alembic revision --autogenerate -m "message"`

## Data and Runtime Files

- Template and data assets live in `data/`.
- Extraction cache is written to `.cache/extraction_cache/`.
- Logs are written to `logs/app.log`.

## Deployment

Container image is defined by [`Dockerfile`](../../../Dockerfile) and runs:
- `streamlit run app.py --server.port 8080 --server.address 0.0.0.0`

Deployment and operations details:
- [`../../../docs/OPERATIONS.md`](../../../docs/OPERATIONS.md)
- [`../../../docs/DATABASE.md`](../../../docs/DATABASE.md)

## Documentation Index

- Docs index: [`../../../docs/README.md`](../../../docs/README.md)
- System architecture: [`../../../docs/ARCHITECTURE.md`](../../../docs/ARCHITECTURE.md)
- Development workflow: [`../../../docs/DEVELOPMENT.md`](../../../docs/DEVELOPMENT.md)
- API and integration contract: [`../../../docs/ARCHITECTURE.md`](../../../docs/ARCHITECTURE.md)
- Extraction details: [`../../../docs/EXTRACTION.md`](../../../docs/EXTRACTION.md)
- COI workflow: [`../../../docs/ARCHITECTURE.md`](../../../docs/ARCHITECTURE.md)
- Testing guide: [`../../../docs/DEVELOPMENT.md`](../../../docs/DEVELOPMENT.md)

## Notes on Scope

- This documentation reflects the current implemented code in this repository.
