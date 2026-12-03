//! Optional assistant / Bitrix-bot plugin boundary.
//! Mirrors Python `core/platform/plugins.py`.

/// True when the optional agent integration is compiled/enabled.
pub fn agent_enabled() -> bool {
    false
}