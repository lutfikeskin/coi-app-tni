//! Minijinja environment for strangler-phase HTML (auth + shell).

use std::sync::Arc;

use minijinja::{Environment, Error as MiniError, Value};
use thiserror::Error;

#[derive(Debug, Error)]
pub enum TemplateError {
    #[error(transparent)]
    Mini(#[from] MiniError),
}

#[derive(Clone)]
pub struct Templates {
    env: Arc<Environment<'static>>,
}

impl Templates {
    pub fn new() -> Result<Self, TemplateError> {
        let mut env = Environment::new();
        env.add_template("auth/base.html", include_str!("../templates/auth/base.html"))?;
        env.add_template(
            "auth/sign_in.html",
            include_str!("../templates/auth/sign_in.html"),
        )?;
        env.add_template(
            "auth/error.html",
            include_str!("../templates/auth/error.html"),
        )?;
        env.add_template(
            "auth/pending.html",
            include_str!("../templates/auth/pending.html"),
        )?;
        env.add_template(
            "auth/denied.html",
            include_str!("../templates/auth/denied.html"),
        )?;
        env.add_template(
            "shell/base.html",
            include_str!("../templates/shell/base.html"),
        )?;
        env.add_template(
            "pages/dashboard.html",
            include_str!("../templates/pages/dashboard.html"),
        )?;
        env.add_template(
            "pages/process_policies.html",
            include_str!("../templates/pages/process_policies.html"),
        )?;
        env.add_template(
            "pages/process_policies_manual_stub.html",
            include_str!("../templates/pages/process_policies_manual_stub.html"),
        )?;
        env.add_template(
            "fragments/process_policies_stepper.html",
            include_str!("../templates/fragments/process_policies_stepper.html"),
        )?;
        env.add_template(
            "fragments/process_policies_upload.html",
            include_str!("../templates/fragments/process_policies_upload.html"),
        )?;
        env.add_template(
            "fragments/process_policies_queue.html",
            include_str!("../templates/fragments/process_policies_queue.html"),
        )?;
        env.add_template(
            "fragments/process_policies_queue_inflight.html",
            include_str!("../templates/fragments/process_policies_queue_inflight.html"),
        )?;
        env.add_template(
            "fragments/process_policies_queue_decisions.html",
            include_str!("../templates/fragments/process_policies_queue_decisions.html"),
        )?;
        env.add_template(
            "fragments/process_policies_run_list.html",
            include_str!("../templates/fragments/process_policies_run_list.html"),
        )?;
        env.add_template(
            "fragments/process_policies_queue_poll.html",
            include_str!("../templates/fragments/process_policies_queue_poll.html"),
        )?;
        env.add_template(
            "fragments/process_policies_queue_hx.html",
            include_str!("../templates/fragments/process_policies_queue_hx.html"),
        )?;
        Ok(Self {
            env: Arc::new(env),
        })
    }

    pub fn render(&self, name: &str, ctx: Value) -> Result<String, TemplateError> {
        let tmpl = self.env.get_template(name)?;
        Ok(tmpl.render(ctx)?)
    }
}
