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
            "shell/base.html",
            include_str!("../templates/shell/base.html"),
        )?;
        env.add_template(
            "pages/dashboard.html",
            include_str!("../templates/pages/dashboard.html"),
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
