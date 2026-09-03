"""Safe one-source SQLite/backup-bundle conversion into empty PostgreSQL."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Iterator
from uuid import uuid4

from sqlalchemy import Boolean, Date, DateTime, JSON, LargeBinary, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from core.application.document_issuances import (
    SOURCE_TO_TARGET_TABLES,
    TARGET_TO_SOURCE_TABLES,
    LEGACY_SOURCE_ONLY_COLUMNS,
    LEGACY_SOURCE_TABLE,
    issuance_values_from_legacy_row,
)
from core.application.identity_service import DEFAULT_TENANT_ID
from core.application.policy_lifecycle import PolicyLifecycleService
from core.application.policy_transactions import PolicyTransactionService
from core.backup_bundle import merge_telemetry_payload
from core.database import (
    Account,
    AccountPartyRole,
    Base,
    Customer,
    DataMigrationRowMap,
    DataMigrationRun,
    Party,
    Policy,
    PolicyEndorsement,
    PolicyMaster,
    PolicyTerm,
    PolicyTransaction,
)
from core.insured_entity import is_organization_name
from core.postgres_schema import verify_postgres_schema
from utils.vehicle_utils import parse_gvw_pounds, parse_vehicle_year

BUNDLE_FORMAT = "insurance_app_backup"
BUNDLE_VERSION = 2
MAX_BUNDLE_MEMBER_BYTES = 512 * 1024 * 1024
MAX_BUNDLE_TOTAL_BYTES = 600 * 1024 * 1024
REQUIRED_BUNDLE_FILES = frozenset(
    {"manifest.json", "insurance_data.db", "coi_holders.json", "telemetry.json"}
)
EXCLUDED_TABLES = frozenset(
    {
        "alembic_version",
        "api_mutation_receipts",
        "gmail_oauth_credentials",
        "oauth_states",
        "web_sessions",
        "web_auth_attempts",
    }
)
LINEAGE_TABLES = frozenset({"data_migration_runs", "data_migration_row_maps"})
SKIPPED_SOURCE_TABLES = EXCLUDED_TABLES | LINEAGE_TABLES
# Artifact metadata is deliberately expired and can be maintained after import.
# Its row map and count remain reconciliation evidence, but its mutable fields
# cannot be used as an immutable target hash baseline.
MUTABLE_TARGET_HASH_TABLES = frozenset({"artifacts"})
TRANSFORMED_TABLES = frozenset(
    {
        "customers",
        "policies",
        "parties",
        "accounts",
        "account_party_roles",
        "policy_masters",
        "policy_terms",
        "policy_transactions",
        "coi_email_operations",
        "vehicles",
        "jobs",
        "job_outbox",
        "artifacts",
        "coi_issuances",
        "document_issuances",
    }
)


class LegacyMigrationError(RuntimeError):
    """Raised when inventory, conversion, or strict verification is unsafe."""


@dataclass(frozen=True)
class PreparedSource:
    input_path: Path
    sqlite_path: Path
    input_sha256: str
    sqlite_sha256: str
    source_format: str
    manifest: dict[str, Any] | None
    telemetry: dict[str, Any] | None
    holders_bytes: bytes | None


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_bundle_members(zf: zipfile.ZipFile) -> None:
    names = {item.filename for item in zf.infolist() if not item.is_dir()}
    if names != REQUIRED_BUNDLE_FILES:
        raise LegacyMigrationError(
            f"Backup contents do not match version {BUNDLE_VERSION}; "
            f"missing_count={len(REQUIRED_BUNDLE_FILES - names)}, "
            f"extra_count={len(names - REQUIRED_BUNDLE_FILES)}."
        )
    total = 0
    for item in zf.infolist():
        path = PurePosixPath(item.filename)
        if path.is_absolute() or ".." in path.parts or len(path.parts) != 1:
            raise LegacyMigrationError("Backup contains an unsafe member path.")
        if item.file_size > MAX_BUNDLE_MEMBER_BYTES:
            raise LegacyMigrationError("Backup member exceeds the safe size limit.")
        total += item.file_size
    if total > MAX_BUNDLE_TOTAL_BYTES:
        raise LegacyMigrationError("Backup exceeds the safe uncompressed size limit.")


@contextmanager
def prepare_source(
    *,
    bundle_path: str | Path | None = None,
    sqlite_path: str | Path | None = None,
) -> Iterator[PreparedSource]:
    """Yield an immutable temporary SQLite copy plus validated bundle sidecars."""
    if (bundle_path is None) == (sqlite_path is None):
        raise LegacyMigrationError("Choose exactly one source: --bundle or --sqlite.")
    input_path = Path(bundle_path or sqlite_path or "")
    if not input_path.is_file():
        raise LegacyMigrationError("Source file does not exist.")
    input_hash = sha256_file(input_path)
    fd, temp_name = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        manifest = None
        telemetry = None
        holders_bytes = None
        if bundle_path is not None:
            try:
                with zipfile.ZipFile(input_path) as zf:
                    _safe_bundle_members(zf)
                    manifest = json.loads(zf.read("manifest.json"))
                    if (
                        manifest.get("format") != BUNDLE_FORMAT
                        or manifest.get("version") != BUNDLE_VERSION
                    ):
                        raise LegacyMigrationError("Unsupported backup manifest format or version.")
                    temp_path.write_bytes(zf.read("insurance_data.db"))
                    telemetry = json.loads(zf.read("telemetry.json"))
                    holders_bytes = zf.read("coi_holders.json")
                    holders_payload = json.loads(holders_bytes)
                    if not isinstance(holders_payload, list):
                        raise LegacyMigrationError("coi_holders.json must contain a JSON array.")
            except (zipfile.BadZipFile, json.JSONDecodeError) as exc:
                raise LegacyMigrationError("Backup ZIP or JSON is invalid.") from exc
            source_format = "unified_backup_v2"
        else:
            with input_path.open("rb") as source, temp_path.open("wb") as target:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    target.write(chunk)
            source_format = "sqlite"
        yield PreparedSource(
            input_path=input_path,
            sqlite_path=temp_path,
            input_sha256=input_hash,
            sqlite_sha256=sha256_file(temp_path),
            source_format=source_format,
            manifest=manifest,
            telemetry=telemetry,
            holders_bytes=holders_bytes,
        )
    finally:
        temp_path.unlink(missing_ok=True)


def _open_source(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _source_tables(connection: sqlite3.Connection) -> list[str]:
    return [
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]


def _schema_revision(connection: sqlite3.Connection, tables: set[str]) -> str | None:
    if "alembic_version" not in tables:
        return None
    row = connection.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
    return str(row[0]) if row else None


def _table_hash(connection: sqlite3.Connection, table: str) -> str:
    columns = [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')]
    order = "id" if "id" in columns else "rowid"
    digest = hashlib.sha256()
    for row in connection.execute(f'SELECT * FROM "{table}" ORDER BY "{order}"'):
        values = [row[column] for column in columns]
        digest.update(
            json.dumps(values, default=str, separators=(",", ":")).encode("utf-8")
        )
        digest.update(b"\n")
    return digest.hexdigest()


def inventory_prepared_source(source: PreparedSource) -> dict[str, Any]:
    connection = _open_source(source.sqlite_path)
    try:
        quick_check = connection.execute("PRAGMA quick_check").fetchone()[0]
        if quick_check != "ok":
            raise LegacyMigrationError("SQLite quick_check failed.")
        all_fk_violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        fk_violations = [
            row
            for row in all_fk_violations
            if str(row[0]) not in SKIPPED_SOURCE_TABLES
            and not (
                str(row[0]) == LEGACY_SOURCE_TABLE
                and str(row[2]) == "additional_interests"
            )
        ]
        tables = _source_tables(connection)
        target_tables = set(Base.metadata.tables)
        unknown = sorted(
            set(tables) - target_tables - SKIPPED_SOURCE_TABLES - set(SOURCE_TO_TARGET_TABLES)
        )
        if unknown:
            raise LegacyMigrationError(f"Unsupported source tables: {unknown}.")
        counts: dict[str, int] = {}
        classifications: dict[str, str] = {}
        hashes: dict[str, str] = {}
        ignored_columns: dict[str, list[str]] = {}
        for table in tables:
            counts[table] = int(
                connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            )
            hashes[table] = _table_hash(connection, table)
            if table in SKIPPED_SOURCE_TABLES:
                classifications[table] = "excluded"
                continue
            target_name = SOURCE_TO_TARGET_TABLES.get(table, table)
            classifications[table] = (
                "transformed" if table in TRANSFORMED_TABLES else "imported"
            )
            source_columns = {
                row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')
            }
            target_columns = {
                column.name for column in Base.metadata.tables[target_name].columns
            }
            allowed_extras = (
                LEGACY_SOURCE_ONLY_COLUMNS if table in SOURCE_TO_TARGET_TABLES else set()
            )
            extras = sorted(source_columns - target_columns - allowed_extras)
            if extras:
                ignored_columns[table] = extras
        if ignored_columns:
            raise LegacyMigrationError(
                f"Source contains unsupported columns: {sorted(ignored_columns)}."
            )
        return {
            "read_only": True,
            "source_format": source.source_format,
            "source_sha256": source.input_sha256,
            "sqlite_sha256": source.sqlite_sha256,
            "source_schema": _schema_revision(connection, set(tables)),
            "quick_check": "ok",
            "foreign_key_violation_count": len(fk_violations),
            "table_count": len(tables),
            "row_count": sum(counts.values()),
            "counts": counts,
            "classifications": classifications,
            "table_hashes": hashes,
            "finding_count": len(fk_violations),
            "findings": [
                {
                    "code": "sqlite_foreign_key_violation",
                    "table": str(row[0]),
                    "row_id": str(row[1]),
                    "parent_table": str(row[2]),
                }
                for row in fk_violations
            ],
            "ok": len(fk_violations) == 0,
        }
    finally:
        connection.close()


def inventory_source(
    *,
    bundle_path: str | Path | None = None,
    sqlite_path: str | Path | None = None,
) -> dict[str, Any]:
    with prepare_source(bundle_path=bundle_path, sqlite_path=sqlite_path) as source:
        report = inventory_prepared_source(source)
    if sha256_file(Path(bundle_path or sqlite_path or "")) != report["source_sha256"]:
        raise LegacyMigrationError("Source changed while it was being inventoried.")
    return report


def _coerce_value(column, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(column.type, JSON):
        if isinstance(value, str):
            return json.loads(value)
        return value
    if isinstance(column.type, DateTime) and not isinstance(value, datetime):
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if isinstance(column.type, Date) and not isinstance(value, date):
        return date.fromisoformat(str(value)[:10])
    if isinstance(column.type, Boolean):
        return bool(value)
    if isinstance(column.type, LargeBinary) and isinstance(value, memoryview):
        return value.tobytes()
    return value


def _source_rows(connection: sqlite3.Connection, table: str) -> Iterator[dict[str, Any]]:
    for row in connection.execute(f'SELECT rowid AS __source_rowid__, * FROM "{table}"'):
        yield dict(row)


def _require_empty_target(connection) -> None:
    populated: list[str] = []
    for table_name in sorted(set(Base.metadata.tables) - LINEAGE_TABLES):
        count = connection.execute(
            text(f'SELECT COUNT(*) FROM "{table_name}"')
        ).scalar_one()
        if count:
            populated.append(table_name)
    if populated:
        raise LegacyMigrationError(
            f"Target contains business data in tables: {populated}. Use a fresh database."
        )


def _id_set(connection, table_name: str) -> set[int]:
    return {
        int(row[0])
        for row in connection.execute(text(f'SELECT id FROM "{table_name}"'))
    }


def _copy_source_tables(
    source_connection: sqlite3.Connection,
    target_connection,
    run_id: str,
    inventory: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, list[tuple[int, int]]]]:
    source_tables = set(inventory["counts"])
    maps: list[dict[str, Any]] = []
    pending_self_refs: dict[str, list[tuple[int, int]]] = {
        "policies": [],
        "account_assignment_decisions": [],
    }
    included_job_ids: set[int] = set()

    def exclude_row(table_name: str, source_id: Any) -> None:
        maps.append(
            {
                "run_id": run_id,
                "source_table": table_name,
                "source_id": str(source_id),
                "target_table": None,
                "target_id": None,
                "action": "excluded",
            }
        )

    for table in Base.metadata.sorted_tables:
        name = table.name
        source_name = TARGET_TO_SOURCE_TABLES.get(name, name)
        if name in SKIPPED_SOURCE_TABLES or source_name not in source_tables:
            continue
        target_columns = {column.name: column for column in table.columns}
        rows: list[dict[str, Any]] = []
        existing_ids: dict[str, set[int]] | None = None
        if name == "document_issuances":
            existing_ids = {
                "policies": _id_set(target_connection, "policies"),
                "customers": _id_set(target_connection, "customers"),
                "additional_interests": _id_set(target_connection, "additional_interests"),
                "app_users": _id_set(target_connection, "app_users"),
            }
        for source_row in _source_rows(source_connection, source_name):
            source_id = source_row.get("id", source_row["__source_rowid__"])
            status = str(source_row.get("status") or "")
            if name == "jobs" and status not in {
                "succeeded",
                "failed",
                "cancelled",
                "ambiguous",
            }:
                exclude_row(name, source_id)
                continue
            if name in {"job_outbox", "artifacts"} and int(
                source_row.get("job_id") or 0
            ) not in included_job_ids:
                exclude_row(name, source_id)
                continue
            if name == "job_outbox" and status in {"pending", "dispatching"}:
                exclude_row(name, source_id)
                continue
            if name == "document_issuances":
                if existing_ids is None:
                    raise LegacyMigrationError("Document issuance import is missing target IDs.")
                values = issuance_values_from_legacy_row(
                    source_row,
                    policy_ids=existing_ids["policies"],
                    customer_ids=existing_ids["customers"],
                    additional_interest_ids=existing_ids["additional_interests"],
                    actor_ids=existing_ids["app_users"],
                )
                if not values["holder_name"]:
                    exclude_row(source_name, source_id)
                    continue
                if values.get("id") is None:
                    values.pop("id", None)
            else:
                try:
                    values = {
                        key: _coerce_value(target_columns[key], value)
                        for key, value in source_row.items()
                        if key in target_columns
                    }
                except (TypeError, ValueError) as exc:
                    raise LegacyMigrationError(
                        f"Source table {name} row ID {source_id} has an invalid typed value."
                    ) from exc
            if name == "jobs":
                included_job_ids.add(int(source_id))
            if name == "policies" and values.get("replaced_by_policy_id") is not None:
                pending_self_refs[name].append(
                    (int(values["id"]), int(values.pop("replaced_by_policy_id")))
                )
            if name == "account_assignment_decisions" and values.get("supersedes_id") is not None:
                pending_self_refs[name].append(
                    (int(values["id"]), int(values.pop("supersedes_id")))
                )
            if name == "coi_email_operations":
                values["attachment_pdf"] = None
            if name == "vehicles":
                values["gvw"] = parse_gvw_pounds(values.get("gvw"))
                values["year"] = parse_vehicle_year(values.get("year"))
            if name == "artifacts":
                values["status"] = "expired"
                values["storage_backend"] = "legacy_unavailable"
                values["storage_key"] = f"legacy-unavailable/{source_id}"
                values["delete_error_code"] = "source_bytes_not_migrated"
            rows.append(values)
            maps.append(
                {
                    "run_id": run_id,
                    "source_table": source_name,
                    "source_id": str(source_id),
                    "target_table": name,
                    "target_id": str(values.get("id", source_id)),
                    "action": "transformed"
                    if source_name in TRANSFORMED_TABLES or name in TRANSFORMED_TABLES
                    else "imported",
                }
            )
        if rows:
            target_connection.execute(table.insert(), rows)

    for name in sorted(source_tables & SKIPPED_SOURCE_TABLES):
        for source_row in _source_rows(source_connection, name):
            source_id = source_row.get("id", source_row["__source_rowid__"])
            exclude_row(name, source_id)
    return maps, pending_self_refs


def _restore_self_refs(session: Session, pending: dict[str, list[tuple[int, int]]]) -> None:
    for policy_id, replaced_id in pending["policies"]:
        if session.get(Policy, replaced_id) is None:
            raise LegacyMigrationError(
                f"Policy {policy_id} references missing replacement policy ID {replaced_id}."
            )
        session.get(Policy, policy_id).replaced_by_policy_id = replaced_id
    decision_table = Base.metadata.tables["account_assignment_decisions"]
    for decision_id, supersedes_id in pending["account_assignment_decisions"]:
        exists = session.execute(
            select(decision_table.c.id).where(decision_table.c.id == supersedes_id)
        ).scalar_one_or_none()
        if exists is None:
            raise LegacyMigrationError(
                f"Assignment decision {decision_id} references missing decision ID {supersedes_id}."
            )
        session.execute(
            decision_table.update()
            .where(decision_table.c.id == decision_id)
            .values(supersedes_id=supersedes_id)
        )


def _valid_customer_bridge(session: Session, customer: Customer) -> bool:
    if not customer.party_id or not customer.account_id:
        return False
    party = session.get(Party, customer.party_id)
    account = session.get(Account, customer.account_id)
    if (
        party is None
        or account is None
        or party.tenant_id != DEFAULT_TENANT_ID
        or account.tenant_id != DEFAULT_TENANT_ID
        or party.party_type != "person"
    ):
        return False
    return (
        session.query(AccountPartyRole)
        .filter_by(account_id=account.id, party_id=party.id, ended_at=None)
        .first()
        is not None
    )


def _new_person_bridge(session: Session, customer: Customer) -> Account:
    party = Party(
        tenant_id=DEFAULT_TENANT_ID,
        party_type="person",
        legal_name=customer.full_name,
        display_name=customer.full_name,
        status="active",
    )
    account = Account(
        tenant_id=DEFAULT_TENANT_ID,
        account_type="personal",
        display_name=customer.full_name,
        status="active",
    )
    session.add_all([party, account])
    session.flush()
    session.add(
        AccountPartyRole(
            tenant_id=DEFAULT_TENANT_ID,
            account_id=account.id,
            party_id=party.id,
            role_code="named_insured",
            is_primary=True,
        )
    )
    customer.party_id = party.id
    customer.account_id = account.id
    return account


def _is_commercial(policy: Policy) -> bool:
    policy_type = (policy.policy_type or "").strip().lower()
    account_type = (policy.account_type or "").strip().lower()
    return (
        account_type == "commercial"
        or (policy_type not in {"", "personal", "personal_auto"})
        or is_organization_name(policy.business_name or "")
    )


def _ensure_commercial_account(session: Session, policy: Policy) -> bool:
    account = session.get(Account, policy.account_id) if policy.account_id else None
    if account is not None and account.tenant_id == DEFAULT_TENANT_ID:
        role = (
            session.query(AccountPartyRole)
            .filter_by(account_id=account.id, role_code="named_insured", ended_at=None)
            .first()
        )
        if role is not None:
            return False
    name = (policy.insured_name or policy.business_name or "").strip()
    if not name:
        policy.account_id = None
        return False
    party = Party(
        tenant_id=DEFAULT_TENANT_ID,
        party_type="organization",
        legal_name=name,
        display_name=name,
        status="active",
    )
    account = Account(
        tenant_id=DEFAULT_TENANT_ID,
        account_type="commercial",
        display_name=name,
        status="active",
    )
    session.add_all([party, account])
    session.flush()
    session.add(
        AccountPartyRole(
            tenant_id=DEFAULT_TENANT_ID,
            account_id=account.id,
            party_id=party.id,
            role_code="named_insured",
            is_primary=True,
        )
    )
    policy.account_id = account.id
    return True


def _normalize_identity_and_lifecycle(session: Session) -> dict[str, int]:
    counts = {
        "person_bridges_created": 0,
        "customer_bridges_invalidated": 0,
        "policies_queued_for_assignment": 0,
        "commercial_accounts_created": 0,
        "policy_masters_created": 0,
        "policy_terms_created": 0,
        "policy_transactions_created": 0,
    }
    for customer in session.query(Customer).order_by(Customer.id):
        if customer.party_id or customer.account_id:
            if not _valid_customer_bridge(session, customer):
                customer.party_id = None
                customer.account_id = None
                counts["customer_bridges_invalidated"] += 1
        ambiguous = bool(customer.needs_real_name_entry) or is_organization_name(
            customer.full_name or ""
        )
        if ambiguous:
            affected = (
                session.query(Policy)
                .filter(Policy.customer_id == customer.id)
                .update({Policy.customer_id: None}, synchronize_session="fetch")
            )
            counts["policies_queued_for_assignment"] += int(affected)
            continue
        if not customer.party_id or not customer.account_id:
            account = _new_person_bridge(session, customer)
            counts["person_bridges_created"] += 1
        else:
            account = session.get(Account, customer.account_id)
        for policy in session.query(Policy).filter(Policy.customer_id == customer.id):
            if not _is_commercial(policy) and policy.account_id is None:
                policy.account_id = account.id

    session.flush()
    for policy in session.query(Policy).order_by(Policy.id):
        if _is_commercial(policy) and _ensure_commercial_account(session, policy):
            counts["commercial_accounts_created"] += 1
    session.flush()

    lifecycle = PolicyLifecycleService(session)
    for policy in session.query(Policy).order_by(Policy.id):
        before_masters = session.query(PolicyMaster).count()
        before_terms = session.query(PolicyTerm).count()
        lifecycle.ensure_master_and_term(policy)
        session.flush()
        counts["policy_masters_created"] += session.query(PolicyMaster).count() - before_masters
        counts["policy_terms_created"] += session.query(PolicyTerm).count() - before_terms

    transaction_service = PolicyTransactionService(session)
    for endorsement in session.query(PolicyEndorsement).order_by(PolicyEndorsement.id):
        parent = session.get(Policy, endorsement.parent_policy_id) if endorsement.parent_policy_id else None
        if parent is None or parent.policy_term_id is None:
            continue
        exists = (
            session.query(PolicyTransaction)
            .filter_by(policy_term_id=parent.policy_term_id, transaction_type="endorsement")
            .first()
        )
        if exists is None:
            transaction_service.record_endorsement(parent, endorsement)
            counts["policy_transactions_created"] += 1
    session.flush()
    return counts


def _reset_sequences(connection) -> None:
    for table in Base.metadata.sorted_tables:
        if "id" not in table.c or table.name == "data_migration_runs":
            continue
        sequence = connection.execute(
            text("SELECT pg_get_serial_sequence(:table_name, 'id')"),
            {"table_name": table.name},
        ).scalar_one_or_none()
        if not sequence:
            continue
        maximum = connection.execute(select(func.max(table.c.id))).scalar_one_or_none()
        if maximum is None:
            connection.execute(text("SELECT setval(:sequence, 1, false)"), {"sequence": sequence})
        else:
            connection.execute(
                text("SELECT setval(:sequence, :maximum, true)"),
                {"sequence": sequence, "maximum": int(maximum)},
            )


def _target_counts(connection) -> dict[str, int]:
    return {
        name: int(connection.execute(select(func.count()).select_from(table)).scalar_one())
        for name, table in sorted(Base.metadata.tables.items())
        if name not in LINEAGE_TABLES
    }


def _target_hashes(connection) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for name, table in sorted(Base.metadata.tables.items()):
        if name in LINEAGE_TABLES or name in MUTABLE_TARGET_HASH_TABLES:
            continue
        statement = select(table)
        if "id" in table.c:
            statement = statement.order_by(table.c.id)
        digest = hashlib.sha256()
        for row in connection.execute(statement).mappings():
            digest.update(
                json.dumps(
                    dict(row),
                    default=str,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            )
            digest.update(b"\n")
        hashes[name] = digest.hexdigest()
    return hashes


def _sequence_findings(connection) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for table in Base.metadata.sorted_tables:
        if "id" not in table.c or table.name == "data_migration_runs":
            continue
        sequence = connection.execute(
            text("SELECT pg_get_serial_sequence(:table_name, 'id')"),
            {"table_name": table.name},
        ).scalar_one_or_none()
        if not sequence:
            continue
        maximum = connection.execute(select(func.max(table.c.id))).scalar_one_or_none()
        sequence_name = str(sequence).rsplit(".", 1)[-1]
        last_value = connection.execute(
            text(
                "SELECT last_value FROM pg_sequences "
                "WHERE schemaname = 'public' AND sequencename = :sequence_name"
            ),
            {"sequence_name": sequence_name},
        ).scalar_one_or_none()
        if maximum is not None and (last_value is None or int(last_value) < int(maximum)):
            findings.append({"code": "sequence_behind", "table": table.name})
    return findings


def migrate_prepared_source(
    source: PreparedSource,
    target_engine: Engine,
    *,
    expected_sha256: str,
    require_empty: bool = True,
    holders_path: str | Path | None = None,
) -> dict[str, Any]:
    if target_engine.dialect.name != "postgresql":
        raise LegacyMigrationError("Target must be PostgreSQL.")
    if not require_empty:
        raise LegacyMigrationError("Populated-target migration is prohibited.")
    if source.input_sha256 != expected_sha256.strip().lower():
        raise LegacyMigrationError("Source SHA-256 does not match --expected-sha256.")
    inventory = inventory_prepared_source(source)
    if not inventory["ok"]:
        raise LegacyMigrationError("Source has SQLite foreign-key violations; review inventory.")
    target_revision = verify_postgres_schema(target_engine)
    source_connection = _open_source(source.sqlite_path)
    run_id = str(uuid4())
    try:
        with target_engine.begin() as target_connection:
            if require_empty:
                _require_empty_target(target_connection)
            run = DataMigrationRun.__table__
            target_connection.execute(
                run.insert().values(
                    id=run_id,
                    source_sha256=source.input_sha256,
                    source_format=source.source_format,
                    source_schema=inventory["source_schema"],
                    target_revision=target_revision,
                    status="running",
                    started_at=datetime.utcnow(),
                    report_json={},
                )
            )
            row_maps, pending = _copy_source_tables(
                source_connection,
                target_connection,
                run_id,
                inventory,
            )
            # Explicit source IDs do not advance PostgreSQL sequences. Repair
            # them before normalization creates any new Party/Account rows.
            _reset_sequences(target_connection)
            session = Session(
                bind=target_connection,
                join_transaction_mode="create_savepoint",
            )
            try:
                _restore_self_refs(session, pending)
                transformed = _normalize_identity_and_lifecycle(session)
                telemetry_counts: dict[str, int] = {}
                if source.telemetry is not None:
                    telemetry = merge_telemetry_payload(session, source.telemetry)
                    telemetry_counts = {
                        "api_usage_imported": telemetry.imported_api_usage,
                        "api_usage_skipped": telemetry.skipped_api_usage,
                        "app_events_imported": telemetry.imported_app_events,
                        "app_events_skipped": telemetry.skipped_app_events,
                        "audit_events_imported": telemetry.imported_audit_events,
                        "audit_events_skipped": telemetry.skipped_audit_events,
                        "errors": len(telemetry.errors),
                    }
                    if telemetry.errors:
                        raise LegacyMigrationError("Telemetry sidecar contains invalid rows.")
                session.flush()
                # The Session owns a savepoint inside the outer all-or-nothing
                # connection transaction. Release it so raw SQLite migrations
                # retain normalization even when no telemetry sidecar commits.
                session.commit()
            finally:
                session.close()
            if row_maps:
                target_connection.execute(DataMigrationRowMap.__table__.insert(), row_maps)
            _reset_sequences(target_connection)
            counts = _target_counts(target_connection)
            target_hashes = _target_hashes(target_connection)
            report = {
                "read_only": False,
                "run_id": run_id,
                "source_format": source.source_format,
                "source_sha256": source.input_sha256,
                "sqlite_sha256": source.sqlite_sha256,
                "source_schema": inventory["source_schema"],
                "target_revision": target_revision,
                "source_counts": inventory["counts"],
                "source_table_hashes": inventory["table_hashes"],
                "source_classifications": inventory["classifications"],
                "target_counts": counts,
                "target_table_hashes": target_hashes,
                "row_map_count": len(row_maps),
                "row_action_counts": {
                    action: sum(1 for row in row_maps if row["action"] == action)
                    for action in ("imported", "transformed", "excluded")
                },
                "transformed_counts": transformed,
                "telemetry_counts": telemetry_counts,
                "identity_assignment_backlog": counts.get("policies", 0)
                and int(
                    target_connection.execute(
                        select(func.count()).select_from(Policy.__table__).where(
                            Policy.__table__.c.customer_id.is_(None)
                        )
                    ).scalar_one()
                ),
                "finding_count": 0,
                "findings": [],
                "ok": True,
            }
            target_connection.execute(
                run.update()
                .where(run.c.id == run_id)
                .values(status="completed", finished_at=datetime.utcnow(), report_json=report)
            )
            if sha256_file(source.input_path) != source.input_sha256:
                raise LegacyMigrationError("Source changed while it was being migrated.")
    finally:
        source_connection.close()
    if sha256_file(source.input_path) != source.input_sha256:
        raise LegacyMigrationError("Source changed while it was being migrated.")
    if source.holders_bytes is not None and holders_path is not None:
        holder_target = Path(holders_path)
        holder_target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(dir=holder_target.parent, suffix=".json")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(source.holders_bytes)
            os.replace(temp_name, holder_target)
        except Exception:
            Path(temp_name).unlink(missing_ok=True)
            raise
    return report


def migrate_source(
    target_engine: Engine,
    *,
    bundle_path: str | Path | None = None,
    sqlite_path: str | Path | None = None,
    expected_sha256: str,
    require_empty: bool = True,
    holders_path: str | Path | None = None,
) -> dict[str, Any]:
    with prepare_source(bundle_path=bundle_path, sqlite_path=sqlite_path) as source:
        return migrate_prepared_source(
            source,
            target_engine,
            expected_sha256=expected_sha256,
            require_empty=require_empty,
            holders_path=holders_path,
        )


def reconcile_source(
    source: PreparedSource,
    target_engine: Engine,
    *,
    strict: bool,
) -> dict[str, Any]:
    inventory = inventory_prepared_source(source)
    target_revision = verify_postgres_schema(target_engine)
    findings: list[dict[str, Any]] = []
    with target_engine.connect() as connection:
        run_row = connection.execute(
            select(DataMigrationRun.__table__).where(
                DataMigrationRun.__table__.c.source_sha256 == source.input_sha256,
                DataMigrationRun.__table__.c.status == "completed",
            )
        ).mappings().one_or_none()
        if run_row is None:
            findings.append({"code": "completed_migration_run_missing"})
            row_map_count = 0
            target_counts = _target_counts(connection)
        else:
            row_map_count = int(
                connection.execute(
                    select(func.count())
                    .select_from(DataMigrationRowMap.__table__)
                    .where(DataMigrationRowMap.__table__.c.run_id == run_row["id"])
                ).scalar_one()
            )
            target_counts = _target_counts(connection)
            expected_maps = sum(inventory["counts"].values())
            if row_map_count != expected_maps:
                findings.append(
                    {
                        "code": "row_accounting_mismatch",
                        "expected": expected_maps,
                        "actual": row_map_count,
                    }
                )
            stored_report = run_row["report_json"] or {}
            if stored_report.get("source_table_hashes") != inventory["table_hashes"]:
                findings.append({"code": "source_hash_mismatch"})
            if stored_report.get("target_counts") != target_counts:
                findings.append({"code": "target_count_drift"})
            if stored_report.get("target_table_hashes") != _target_hashes(connection):
                findings.append({"code": "target_hash_drift"})
        fk_rows = connection.execute(
            text(
                "SELECT conrelid::regclass::text AS table_name, conname "
                "FROM pg_constraint WHERE contype = 'f' AND NOT convalidated"
            )
        ).mappings().all()
        for row in fk_rows:
            findings.append(
                {"code": "unvalidated_foreign_key", "table": row["table_name"]}
            )
        findings.extend(_sequence_findings(connection))
    report = {
        "read_only": True,
        "source_sha256": source.input_sha256,
        "target_revision": target_revision,
        "source_counts": inventory["counts"],
        "target_counts": target_counts,
        "row_map_count": row_map_count,
        "finding_count": len(findings),
        "findings": findings,
        "ok": len(findings) == 0,
        "strict": bool(strict),
    }
    return report
