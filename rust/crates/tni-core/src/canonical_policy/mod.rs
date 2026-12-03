//! Source-neutral canonical policy contract (stub).

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct CanonicalPolicyDraft {
    pub schema_version: u32,
}

impl CanonicalPolicyDraft {
    pub fn new() -> Self {
        Self { schema_version: 1 }
    }
}