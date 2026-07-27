import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  ApiError,
  getProcessPoliciesManual,
  submitProcessPoliciesManual,
  type ProcessPoliciesManualOptionsData,
} from "../../api/client";
import { redirectToSignIn } from "../../app/auth";
import { RouteState } from "../../app/RouteState";

function valuesFromForm(data: ProcessPoliciesManualOptionsData): Record<string, string> {
  const next: Record<string, string> = {
    policy_type: data.policy_type,
    classification_confidence: data.classification_confidence,
  };
  for (const field of data.fields) {
    next[field.name] = field.value ?? "";
  }
  return next;
}

export function ManualEntryPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const redirected = useRef(false);
  const [draft, setDraft] = useState<Record<string, string> | null>(null);
  const [formError, setFormError] = useState("");
  const [serverForm, setServerForm] = useState<ProcessPoliciesManualOptionsData | null>(null);

  const options = useQuery({
    queryKey: ["process-policies", "manual"],
    queryFn: ({ signal }) => getProcessPoliciesManual(signal),
  });

  const submit = useMutation({
    mutationFn: (values: Record<string, string>) =>
      submitProcessPoliciesManual({ values }),
    onSuccess: (response) => {
      if (response.data.saved) {
        void queryClient.invalidateQueries({ queryKey: ["process-policies"] });
        void navigate("/policies/process");
        return;
      }
      setFormError(response.data.message || "Manual entry could not be saved.");
      if (response.data.form) {
        setServerForm(response.data.form);
        setDraft(valuesFromForm(response.data.form));
      }
    },
  });

  const errors = [options.error, submit.error];
  const authenticationError = errors.find((error) => error instanceof ApiError && error.status === 401) as ApiError | undefined;
  const forbiddenError = errors.find((error) => error instanceof ApiError && error.status === 403) as ApiError | undefined;

  useEffect(() => {
    if (!redirected.current && authenticationError) {
      redirected.current = true;
      redirectToSignIn();
    }
  }, [authenticationError]);

  if (authenticationError) {
    return <RouteState title="Your session has ended." message="Sign in again to continue manual entry." reference={authenticationError.correlationId} />;
  }
  if (forbiddenError) {
    return <RouteState title="You cannot create policies manually." message="Your account does not have policy write access." reference={forbiddenError.correlationId} />;
  }

  const data = serverForm ?? options.data?.data;
  const values = draft ?? (data ? valuesFromForm(data) : {});
  const fieldErrors = Object.fromEntries(
    (data?.fields ?? []).filter((field) => field.error).map((field) => [field.name, field.error]),
  );

  return (
    <main id="main-content" className="pp-page" tabIndex={-1}>
      <nav className="pp-breadcrumb" aria-label="Breadcrumb">
        <Link to="/policies/process">Process Policies</Link>
        <span>/</span>
        <span>Manual entry</span>
      </nav>
      <header className="pp-page-header">
        <div>
          <p>Create policy</p>
          <h1>Manual entry</h1>
          <span>Enter required identity and policy fields. Validation stays on the server.</span>
        </div>
      </header>
      {options.isPending ? <div className="pp-skeleton" aria-hidden="true"><span /><span /></div> : null}
      {options.isError ? (
        <section className="pp-section-error" aria-live="polite">
          <strong>Manual entry options unavailable</strong>
          <button type="button" className="secondary-action" onClick={() => void options.refetch()}>Retry</button>
        </section>
      ) : null}
      {data ? (
        <form
          className="pp-manual-form"
          onSubmit={(event) => {
            event.preventDefault();
            setFormError("");
            submit.mutate(values);
          }}
        >
          {(formError || data.error) ? <p className="pp-error-text" role="alert">{formError || data.error}</p> : null}
          {data.fields.map((field) => (
            <label key={field.name} className="pp-field">
              {field.label}
              <input
                type={field.input_type === "date" ? "date" : "text"}
                value={values[field.name] ?? ""}
                onChange={(event) =>
                  setDraft({ ...values, [field.name]: event.target.value })
                }
                aria-invalid={Boolean(fieldErrors[field.name])}
              />
              {fieldErrors[field.name] ? <span className="pp-field-error">{fieldErrors[field.name]}</span> : null}
            </label>
          ))}
          <label className="pp-field">
            Policy type
            <select
              value={values.policy_type ?? data.policy_type}
              onChange={(event) =>
                setDraft({ ...values, policy_type: event.target.value })
              }
            >
              {data.policy_type_options.map((option) => (
                <option key={option} value={option}>{option}</option>
              ))}
            </select>
          </label>
          <label className="pp-field">
            Classification confidence
            <select
              value={values.classification_confidence ?? data.classification_confidence}
              onChange={(event) =>
                setDraft({ ...values, classification_confidence: event.target.value })
              }
            >
              {data.confidence_options.map((option) => (
                <option key={option} value={option}>{option}</option>
              ))}
            </select>
          </label>
          <div className="pp-row-actions">
            <Link className="secondary-action" to="/policies/process">Cancel</Link>
            <button type="submit" className="primary-action" disabled={submit.isPending}>
              {submit.isPending ? "Saving…" : "Save policy"}
            </button>
          </div>
        </form>
      ) : null}
    </main>
  );
}
