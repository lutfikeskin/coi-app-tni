//! Extraction pipeline stub.
//!
//! Target flow (from AGENTS.md):
//! preflight → route → product module → provider → validate
//! → optional verifier → canonicalize

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExtractionStrategy {
    OneShot,
    Targeted,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ValidationOutcome {
    Pass,
    Review,
    Block,
}

/// Placeholder entry until the Python pipeline is ported.
pub fn pipeline_name() -> &'static str {
    "extraction"
}
