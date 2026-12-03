//! Integrations mirroring Python `integrations/`.
//! Optional agent adapters must remain absent-safe.

pub mod agent;
pub mod bigquery;
pub mod bitrix;

#[allow(unused_imports)]
use tni_core as _;
