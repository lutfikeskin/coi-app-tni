"""Unit tests for extraction contract env overrides and fingerprint inputs."""

from __future__ import annotations

import importlib
import sys

import pytest

_ENV_KEYS = ("COI_ROUTING_MODEL", "COI_EXTRACTION_MODEL", "COI_THINKING_BUDGET")


def _clear_contract_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _reload_extraction_contract():
    import core.extraction_contract as contract

    return importlib.reload(contract)


def _reload_modules_extraction_contract():
    modules_contract = sys.modules.get("modules.extraction.extraction_contract")
    if modules_contract is not None:
        return importlib.reload(modules_contract)
    from modules.extraction import extraction_contract as mod

    return mod


@pytest.fixture
def restore_extraction_contract(monkeypatch: pytest.MonkeyPatch):
    """Keep module-level defaults restored after env-reload tests."""
    _clear_contract_env(monkeypatch)
    yield
    _clear_contract_env(monkeypatch)
    _reload_extraction_contract()
    _reload_modules_extraction_contract()


def test_defaults_when_env_unset(monkeypatch, restore_extraction_contract):
    _clear_contract_env(monkeypatch)
    contract = _reload_extraction_contract()

    assert contract.ROUTING_MODEL == "gemini-3.1-flash-lite"
    assert contract.EXTRACTION_MODEL == "gemini-3.1-flash-lite"
    assert contract.THINKING_BUDGET == 0

    fingerprint = contract.extraction_contract_fingerprint()
    assert fingerprint == contract.extraction_contract_fingerprint()
    assert len(fingerprint) == 16


def test_env_override_changes_models_and_fingerprint(monkeypatch, restore_extraction_contract):
    _clear_contract_env(monkeypatch)
    default_contract = _reload_extraction_contract()
    default_fingerprint = default_contract.extraction_contract_fingerprint()

    monkeypatch.setenv("COI_ROUTING_MODEL", "gemini-override-routing")
    monkeypatch.setenv("COI_EXTRACTION_MODEL", "gemini-override-extraction")
    monkeypatch.setenv("COI_THINKING_BUDGET", "128")
    overridden = _reload_extraction_contract()

    assert overridden.ROUTING_MODEL == "gemini-override-routing"
    assert overridden.EXTRACTION_MODEL == "gemini-override-extraction"
    assert overridden.THINKING_BUDGET == 128
    assert overridden.extraction_contract_fingerprint() != default_fingerprint


def test_empty_env_falls_back_to_defaults(monkeypatch, restore_extraction_contract):
    monkeypatch.setenv("COI_ROUTING_MODEL", "  ")
    monkeypatch.setenv("COI_EXTRACTION_MODEL", "")
    monkeypatch.setenv("COI_THINKING_BUDGET", "")
    contract = _reload_extraction_contract()

    assert contract.ROUTING_MODEL == contract.DEFAULT_ROUTING_MODEL
    assert contract.EXTRACTION_MODEL == contract.DEFAULT_EXTRACTION_MODEL
    assert contract.THINKING_BUDGET == contract.DEFAULT_THINKING_BUDGET


def test_invalid_thinking_budget_falls_back_to_zero():
    from core.extraction_contract import _resolve_thinking_budget

    assert _resolve_thinking_budget("not-a-number") == 0
    assert _resolve_thinking_budget("  ") == 0
    assert _resolve_thinking_budget(None) == 0
    assert _resolve_thinking_budget("64") == 64


def test_modules_extraction_contract_reexports(monkeypatch, restore_extraction_contract):
    _clear_contract_env(monkeypatch)
    _reload_extraction_contract()
    mod = _reload_modules_extraction_contract()

    assert mod.ROUTING_MODEL == "gemini-3.1-flash-lite"
    assert mod.EXTRACTION_MODEL == "gemini-3.1-flash-lite"
    assert mod.THINKING_BUDGET == 0
    assert callable(mod.extraction_contract_fingerprint)
    assert "ROUTING_MODEL" in mod.__all__
    assert "EXTRACTION_MODEL" in mod.__all__
    assert "THINKING_BUDGET" in mod.__all__
