from contextlib import contextmanager
from types import SimpleNamespace

import pyarrow as pa

import views.edit_dialog as edit_dialog
from views.edit_dialog import history_changes_dataframe


def test_history_changes_dataframe_serializes_collection_values_for_arrow():
    dataframe = history_changes_dataframe(
        [
            {
                "field": "insured_name",
                "old_value": "Old Insured",
                "new_value": "New Insured",
            },
            {
                "field": "vehicles",
                "old_value": [("VINOLD123456", "2019", "Ford")],
                "new_value": [("VINNEW123456", "2020", "Ford")],
            },
        ]
    )

    assert dataframe["old_value"].tolist() == [
        "Old Insured",
        "[('VINOLD123456', '2019', 'Ford')]",
    ]
    assert dataframe["new_value"].tolist() == [
        "New Insured",
        "[('VINNEW123456', '2020', 'Ford')]",
    ]
    pa.Table.from_pandas(dataframe)


def test_edit_dialog_reloads_policy_in_fresh_runtime_scope(monkeypatch):
    policy = SimpleNamespace(id=42, policy_number="P-42")
    service = SimpleNamespace(get_policy_for_edit=lambda policy_id: policy if policy_id == 42 else None)
    events = []

    class Runtime:
        @contextmanager
        def session_scope(self):
            events.append("opened")
            yield "fresh-session"
            events.append("closed")

        def portfolio(self, session, actor=None):
            events.append((session, actor))
            return service

    monkeypatch.setattr(edit_dialog.st, "session_state", {})
    monkeypatch.setattr(edit_dialog, "current_audit_actor", lambda state: "current-actor")
    monkeypatch.setattr(
        edit_dialog,
        "_render_edit_policy_dialog",
        lambda loaded_policy, loaded_service: events.append(
            (loaded_policy, loaded_service)
        ),
    )

    edit_dialog.edit_policy_dialog.__wrapped__(42, Runtime())

    assert events == [
        "opened",
        ("fresh-session", "current-actor"),
        (policy, service),
        "closed",
    ]


def test_edit_dialog_handles_policy_deleted_between_reruns(monkeypatch):
    errors = []
    service = SimpleNamespace(get_policy_for_edit=lambda policy_id: None)

    class Runtime:
        @contextmanager
        def session_scope(self):
            yield "fresh-session"

        def portfolio(self, session, actor=None):
            return service

    monkeypatch.setattr(edit_dialog.st, "session_state", {})
    monkeypatch.setattr(edit_dialog.st, "error", errors.append)
    monkeypatch.setattr(edit_dialog, "current_audit_actor", lambda state: None)

    edit_dialog.edit_policy_dialog.__wrapped__(404, Runtime())

    assert errors == ["This policy no longer exists."]
