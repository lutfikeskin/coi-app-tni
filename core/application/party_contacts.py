"""Phones and emails of parties, where each source manages only its own rows."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from core.contact_points import ContactPointInput
from core.database import Party, PartyContactPoint


@dataclass(frozen=True)
class ContactPointSyncResult:
    added: int
    updated: int
    ended: int
    unchanged: int

    @property
    def changed(self) -> bool:
        return bool(self.added or self.updated or self.ended)


class PartyContactService:
    def __init__(self, session):
        self.session = session

    def _require_party(self, *, tenant_id: int, party_id: int) -> Party:
        party = self.session.get(Party, party_id)
        if party is None or int(party.tenant_id) != int(tenant_id):
            raise ValueError("Party is outside the active tenant.")
        return party

    def _active(self, *, tenant_id: int, party_id: int):
        return self.session.query(PartyContactPoint).filter(
            PartyContactPoint.tenant_id == int(tenant_id),
            PartyContactPoint.party_id == int(party_id),
            PartyContactPoint.ended_at.is_(None),
        )

    def sync_source_points(
        self,
        *,
        tenant_id: int,
        party_id: int,
        source: str,
        points: list[ContactPointInput],
        seen_at: datetime,
        complete: bool,
    ) -> ContactPointSyncResult:
        """Make ``source``'s active rows match ``points``; never touch other sources.

        Rows no longer present are ended only when ``complete`` says the
        source's answer was read in full.
        """
        party = self._require_party(tenant_id=tenant_id, party_id=party_id)
        active = self._active(tenant_id=tenant_id, party_id=party.id).all()
        own = {(row.kind, row.normalized_value): row for row in active if row.source == source}
        wanted = {(point.kind, point.normalized_value): point for point in points}
        added = updated = ended = unchanged = 0

        if complete:
            for key, row in own.items():
                if key not in wanted:
                    row.ended_at = seen_at
                    row.is_primary = False
                    ended += 1
            # End rows first so their primary flags and unique slots are free.
            self.session.flush()

        rows_by_key: dict[tuple[str, str], PartyContactPoint] = {}
        for key, point in wanted.items():
            row = own.get(key)
            if row is None:
                row = PartyContactPoint(
                    tenant_id=int(tenant_id),
                    party_id=party.id,
                    kind=point.kind,
                    value=point.value,
                    normalized_value=point.normalized_value,
                    label=point.label,
                    is_primary=False,
                    source=source,
                    first_seen_at=seen_at,
                    last_seen_at=seen_at,
                )
                self.session.add(row)
                added += 1
            elif row.value != point.value or row.label != point.label:
                row.value = point.value
                row.label = point.label
                row.last_seen_at = seen_at
                updated += 1
            else:
                row.last_seen_at = seen_at
                unchanged += 1
            rows_by_key[key] = row

        # Primary per kind: another source's primary wins; otherwise the first
        # value this source supplied becomes primary.
        other_primary_kinds = {
            row.kind for row in active if row.source != source and row.is_primary
        }
        first_by_kind: dict[str, tuple[str, str]] = {}
        for key in wanted:
            first_by_kind.setdefault(key[0], key)
        own_rows = [row for row in own.values() if row.ended_at is None]
        own_rows += [row for row in rows_by_key.values() if row not in own_rows]
        for kind, key in first_by_kind.items():
            if kind in other_primary_kinds:
                continue
            target = rows_by_key[key]
            for row in own_rows:
                # Includes rows kept active by a partial answer.
                if row.kind == kind and row is not target and row.is_primary:
                    row.is_primary = False
            self.session.flush()
            target.is_primary = True
        self.session.flush()
        return ContactPointSyncResult(added, updated, ended, unchanged)

    def active_points(self, *, tenant_id: int, party_id: int) -> list[PartyContactPoint]:
        """Active rows, primary first, then phones before emails, then oldest first."""
        return (
            self._active(tenant_id=tenant_id, party_id=party_id)
            .order_by(
                PartyContactPoint.is_primary.desc(),
                PartyContactPoint.kind.desc(),
                PartyContactPoint.id,
            )
            .all()
        )
