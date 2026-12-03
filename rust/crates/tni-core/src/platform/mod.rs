//! Platform utilities (config, plugins, production validation).

pub mod artifact_fs;
pub mod config;
pub mod plugins;
pub mod production;
pub mod schema;

pub use config::WebSettings;