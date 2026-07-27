import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  ApiError,
  discardProcessPoliciesReviewDraft,
  getProcessPoliciesReview,
  saveProcessPoliciesReview,
  skipProcessPoliciesReview,
  upsertProcessPoliciesReviewDraft,
  type ProcessPoliciesReviewData,
  type ProcessPoliciesReviewCollectionEditor,
} from "../../api/client";
import { redirectToSignIn } from "../../app/auth";
import { RouteState } from "../../app/RouteState";
import { MutationFeedback } from "../database/MutationFeedback";

type CollectionKind = "vehicles" | "drivers" | "coverages" | "interests";

function editorRows(editor: ProcessPoliciesReviewCollectionEditor | null | undefined) {
  return (editor?.rows ?? []).map((row) => ({ ...(row.values ?? {}) }));
}

function buildCollections(
  vehicleRows: Array<Record<string, string>>,
  driverRows: Array<Record<string, string>>,
  coverageRows: Array<Record<string, string>>,
  interestRows: Array<Record<string, string>>,
  present: Record<CollectionKind, boolean>,
) {
  return {
    vehicles: present.vehicles ? vehicleRows : null,
    drivers: present.drivers ? driverRows : null,
    coverages: present.coverages ? coverageRows : null,
    interests: present.interests ? interestRows : null,
  };
}

function policyMap(data: ProcessPoliciesReviewData) {
  const next: Record<string, string> = {};
  for (const field of data.editable_policy_fields ?? []) {
    next[field.name] = field.value;
  }
  return next;
}

function ReviewWorkbench({
  jobUuid,
  initial,
}: {
  jobUuid: string;
  initial: ProcessPoliciesReviewData;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const autosaveTimer = useRef<number | null>(null);

  const [draftVersion, setDraftVersion] = useState(initial.draft_version ?? 0);
  const [saveKey] = useState(initial.save_idempotency_key ?? "");
  const [skipKey] = useState(initial.skip_idempotency_key ?? "");
  const [policyValues, setPolicyValues] = useState(() => policyMap(initial));
  const [vehicleRows, setVehicleRows] = useState(() => editorRows(initial.vehicle_editor));
  const [driverRows, setDriverRows] = useState(() => editorRows(initial.driver_editor));
  const [coverageRows, setCoverageRows] = useState(() => editorRows(initial.coverage_editor));
  const [interestRows, setInterestRows] = useState(() => editorRows(initial.interest_editor));
  const [collectionsPresent, setCollectionsPresent] = useState<Record<CollectionKind, boolean>>({
    vehicles: Boolean(initial.vehicle_editor?.enabled),
    drivers: Boolean(initial.driver_editor?.enabled),
    coverages: Boolean(initial.coverage_editor?.enabled),
    interests: Boolean(initial.interest_editor?.enabled),
  });
  const [duplicateAction, setDuplicateAction] = useState(initial.selected_duplicate_action || "");
  const [confirmExistingUpdate, setConfirmExistingUpdate] = useState(false);
  const [customerMatchAction, setCustomerMatchAction] = useState(
    initial.customer_match?.denied
      ? "deny"
      : initial.customer_match?.confirmed_customer_id
        ? "confirm"
        : "",
  );
  const [confirmCustomerId, setConfirmCustomerId] = useState<number | null>(
    initial.customer_match?.confirmed_customer_id ?? initial.customer_match?.customer_id ?? null,
  );
  const [commercialOwnerName, setCommercialOwnerName] = useState(
    initial.customer_match?.commercial_owner_name || "",
  );
  const [relatedPolicyId, setRelatedPolicyId] = useState<number | null>(null);
  const [relationshipType, setRelationshipType] = useState("");
  const [dirty, setDirty] = useState(false);
  const [draftNotice, setDraftNotice] = useState(initial.draft_notice || "");
  const [draftError, setDraftError] = useState<unknown>(null);
  const [display, setDisplay] = useState(initial);

  useEffect(() => {
    function guard(event: BeforeUnloadEvent) {
      if (dirty) event.preventDefault();
    }
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, [dirty]);

  function applyServerReview(data: ProcessPoliciesReviewData) {
    setDisplay(data);
    setDraftVersion(data.draft_version ?? 0);
    setPolicyValues(policyMap(data));
    setVehicleRows(editorRows(data.vehicle_editor));
    setDriverRows(editorRows(data.driver_editor));
    setCoverageRows(editorRows(data.coverage_editor));
    setInterestRows(editorRows(data.interest_editor));
    setCollectionsPresent({
      vehicles: Boolean(data.vehicle_editor?.enabled),
      drivers: Boolean(data.driver_editor?.enabled),
      coverages: Boolean(data.coverage_editor?.enabled),
      interests: Boolean(data.interest_editor?.enabled),
    });
    setDuplicateAction(data.selected_duplicate_action || "");
    setDirty(false);
    setDraftNotice(data.draft_notice || "");
  }

  const draftMutation = useMutation({
    mutationFn: () =>
      upsertProcessPoliciesReviewDraft(jobUuid, {
        expected_draft_version: draftVersion,
        policy_overrides: policyValues,
        collections: buildCollections(
          vehicleRows,
          driverRows,
          coverageRows,
          interestRows,
          collectionsPresent,
        ),
        duplicate_action: duplicateAction || null,
        confirm_customer_id: confirmCustomerId,
        customer_match_action: customerMatchAction || null,
        deny_customer_match: customerMatchAction === "deny",
        commercial_owner_name: commercialOwnerName,
      }),
    onSuccess: (response) => {
      setDraftVersion(response.data.draft_version ?? 0);
      setDisplay((current) => ({
        ...current,
        draft_version: response.data.draft_version,
        has_draft: response.data.has_draft,
        draft_notice: response.data.draft_notice,
        draft_notice_tone: response.data.draft_notice_tone,
        editable_policy_fields: response.data.editable_policy_fields,
        vehicle_editor: response.data.vehicle_editor,
        driver_editor: response.data.driver_editor,
        coverage_editor: response.data.coverage_editor,
        interest_editor: response.data.interest_editor,
      }));
      setDirty(false);
      setDraftNotice(response.data.draft_notice || "Draft saved.");
      setDraftError(null);
      void queryClient.invalidateQueries({ queryKey: ["process-policies", "queue"] });
    },
    onError: (error) => {
      setDraftError(error);
    },
  });

  useEffect(() => {
    if (!dirty) return;
    if (autosaveTimer.current) window.clearTimeout(autosaveTimer.current);
    autosaveTimer.current = window.setTimeout(() => {
      draftMutation.mutate();
    }, 400);
    return () => {
      if (autosaveTimer.current) window.clearTimeout(autosaveTimer.current);
    };
    // draftMutation identity changes often; mutate against latest editor state only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    dirty,
    draftVersion,
    policyValues,
    vehicleRows,
    driverRows,
    coverageRows,
    interestRows,
    collectionsPresent,
    duplicateAction,
    confirmCustomerId,
    customerMatchAction,
    commercialOwnerName,
  ]);

  const discardMutation = useMutation({
    mutationFn: () => discardProcessPoliciesReviewDraft(jobUuid),
    onSuccess: (response) => {
      applyServerReview(response.data);
      setDraftNotice(response.data.draft_notice || "Draft discarded.");
      setDraftError(null);
    },
    onError: (error) => setDraftError(error),
  });

  const saveMutation = useMutation({
    mutationFn: () =>
      saveProcessPoliciesReview(
        jobUuid,
        {
          policy_overrides: policyValues,
          collections: buildCollections(
            vehicleRows,
            driverRows,
            coverageRows,
            interestRows,
            collectionsPresent,
          ),
          duplicate_action: duplicateAction || null,
          confirm_existing_update: confirmExistingUpdate,
          confirm_customer_id: confirmCustomerId,
          customer_match_action: customerMatchAction || null,
          deny_customer_match: customerMatchAction === "deny",
          commercial_owner_name: commercialOwnerName,
          related_policy_id: relatedPolicyId,
          relationship_type: relationshipType || null,
        },
        saveKey || crypto.randomUUID(),
      ),
    onSuccess: (response) => {
      setDirty(false);
      void queryClient.invalidateQueries({ queryKey: ["process-policies"] });
      if (response.data.next_job_uuid) {
        void navigate(`/policies/process/jobs/${response.data.next_job_uuid}/review`);
        return;
      }
      void navigate("/policies/process");
    },
  });

  const skipMutation = useMutation({
    mutationFn: () => skipProcessPoliciesReview(jobUuid, skipKey || crypto.randomUUID()),
    onSuccess: (response) => {
      setDirty(false);
      void queryClient.invalidateQueries({ queryKey: ["process-policies"] });
      if (response.data.next_job_uuid) {
        void navigate(`/policies/process/jobs/${response.data.next_job_uuid}/review`);
        return;
      }
      void navigate("/policies/process");
    },
  });

  const busy = draftMutation.isPending || discardMutation.isPending || saveMutation.isPending || skipMutation.isPending;
  const editableFields = display.editable_policy_fields ?? [];
  const diffRows = display.diff_rows ?? [];
  const relatedPolicies = display.related_policies ?? [];
  const repairNotes = display.repair_notes ?? [];

  function markDirty() {
    setDirty(true);
    setDraftNotice("");
    setDraftError(null);
  }

  function updateCollection(kind: CollectionKind, index: number, field: string, value: string) {
    const setter =
      kind === "vehicles" ? setVehicleRows
      : kind === "drivers" ? setDriverRows
      : kind === "coverages" ? setCoverageRows
      : setInterestRows;
    setter((rows) => rows.map((row, rowIndex) => (rowIndex === index ? { ...row, [field]: value } : row)));
    setCollectionsPresent((current) => ({ ...current, [kind]: true }));
    markDirty();
  }

  function addCollectionRow(kind: CollectionKind, template: Record<string, string>) {
    const setter =
      kind === "vehicles" ? setVehicleRows
      : kind === "drivers" ? setDriverRows
      : kind === "coverages" ? setCoverageRows
      : setInterestRows;
    setter((rows) => [...rows, { ...template }]);
    setCollectionsPresent((current) => ({ ...current, [kind]: true }));
    markDirty();
  }

  function removeCollectionRow(kind: CollectionKind, index: number) {
    const setter =
      kind === "vehicles" ? setVehicleRows
      : kind === "drivers" ? setDriverRows
      : kind === "coverages" ? setCoverageRows
      : setInterestRows;
    setter((rows) => rows.filter((_, rowIndex) => rowIndex !== index));
    setCollectionsPresent((current) => ({ ...current, [kind]: true }));
    markDirty();
  }

  function renderCollection(
    kind: CollectionKind,
    title: string,
    rows: Array<Record<string, string>>,
    editor: ProcessPoliciesReviewCollectionEditor | null | undefined,
  ) {
    if (!editor) return null;
    const fields = Object.keys(rows[0] || editor.rows?.[0]?.values || {});
    return (
      <section className="pp-review-section" aria-label={title}>
        <div className="pp-section-heading">
          <h3>{title}</h3>
          {editor.blocked_reason ? <p className="pp-warning">{editor.blocked_reason}</p> : null}
          {editor.collection_error ? <p className="pp-field-error">{editor.collection_error}</p> : null}
        </div>
        {rows.map((row, index) => (
          <div className="pp-collection-row" key={`${kind}-${index}`}>
            <div className="pp-collection-grid">
              {fields.map((field) => (
                <label className="pp-field" key={field}>
                  {field.replaceAll("_", " ")}
                  <input
                    value={row[field] || ""}
                    disabled={!editor.enabled || busy}
                    onChange={(event) => updateCollection(kind, index, field, event.target.value)}
                  />
                </label>
              ))}
            </div>
            {editor.enabled ? (
              <button type="button" className="secondary-action" disabled={busy} onClick={() => removeCollectionRow(kind, index)}>
                Remove row
              </button>
            ) : null}
          </div>
        ))}
        {editor.enabled ? (
          <button
            type="button"
            className="secondary-action"
            disabled={busy}
            onClick={() => addCollectionRow(kind, Object.fromEntries(fields.map((field) => [field, ""])))}
          >
            Add {title.toLowerCase().replace(/s$/, "")}
          </button>
        ) : null}
      </section>
    );
  }

  return (
    <div
      onClickCapture={(event) => {
        if (!dirty || !(event.target instanceof Element) || !event.target.closest("a")) return;
        if (!window.confirm("Discard unsaved review changes?")) event.preventDefault();
      }}
    >
      <header className="pp-page-header">
        <div>
          <p>Process Policies</p>
          <h1>{display.display_filename}</h1>
          <span>{display.classification_summary || "Review extracted policy fields before saving."}</span>
        </div>
        <div className="pp-header-actions">
          {display.can_skip ? (
            <button type="button" className="secondary-action" disabled={busy} onClick={() => skipMutation.mutate()}>
              Discard
            </button>
          ) : null}
          <button type="button" className="secondary-action" disabled={busy || !display.has_draft} onClick={() => discardMutation.mutate()}>
            Discard draft
          </button>
          {display.can_save ? (
            <button type="button" className="primary-action" disabled={busy} onClick={() => saveMutation.mutate()}>
              Confirm &amp; Save
            </button>
          ) : null}
        </div>
      </header>

      {!display.available ? <p className="pp-warning" role="status">{display.unavailable_reason || "Review is unavailable."}</p> : null}
      {draftNotice ? <p className={`pp-${display.draft_notice_tone === "error" ? "warning" : "success"}`} role="status">{draftNotice}</p> : null}
      <MutationFeedback error={draftError || saveMutation.error || skipMutation.error} />

      <div className="pp-review-layout">
        <section className="pp-review-document" aria-label="Source document">
          {display.document_href ? (
            <iframe title={`Source PDF for ${display.display_filename}`} src={display.document_href} />
          ) : (
            <p className="pp-empty">No source PDF is available for this job.</p>
          )}
        </section>

        <section className="pp-review-editors" aria-label="Review editors">
          {display.customer_match ? (
            <section className="pp-review-section">
              <div className="pp-section-heading"><h3>Customer match</h3></div>
              <p className="pp-summary">
                {display.customer_match.customer_name || "No customer"} · {display.customer_match.confidence}
                {display.customer_match.reason ? ` — ${display.customer_match.reason}` : ""}
              </p>
              {display.customer_match.needs_confirm ? (
                <div className="pp-row-actions">
                  <button
                    type="button"
                    className="secondary-action"
                    disabled={busy}
                    onClick={() => {
                      setCustomerMatchAction("confirm");
                      setConfirmCustomerId(display.customer_match?.customer_id ?? null);
                      markDirty();
                    }}
                  >
                    Confirm match
                  </button>
                  <button
                    type="button"
                    className="secondary-action"
                    disabled={busy}
                    onClick={() => {
                      setCustomerMatchAction("deny");
                      setConfirmCustomerId(null);
                      markDirty();
                    }}
                  >
                    Deny match
                  </button>
                </div>
              ) : null}
              <label className="pp-field">
                Commercial owner name
                <input
                  value={commercialOwnerName}
                  disabled={busy}
                  onChange={(event) => {
                    setCommercialOwnerName(event.target.value);
                    markDirty();
                  }}
                />
              </label>
            </section>
          ) : null}

          {display.duplicate ? (
            <section className="pp-review-section">
              <div className="pp-section-heading"><h3>Duplicate decision</h3></div>
              <p className="pp-summary">{display.duplicate.outcome_label || display.duplicate.message}</p>
              {display.duplicate.has_existing_policy ? (
                <div className="pp-row-actions">
                  <label className="pp-confirm">
                    <input
                      type="radio"
                      name="duplicate_action"
                      checked={duplicateAction === "update_existing"}
                      onChange={() => {
                        setDuplicateAction("update_existing");
                        markDirty();
                      }}
                    />
                    Update existing policy
                  </label>
                  {display.duplicate.create_new_allowed ? (
                    <label className="pp-confirm">
                      <input
                        type="radio"
                        name="duplicate_action"
                        checked={duplicateAction === "create_new"}
                        onChange={() => {
                          setDuplicateAction("create_new");
                          markDirty();
                        }}
                      />
                      Create new policy
                    </label>
                  ) : null}
                </div>
              ) : null}
              {display.duplicate.has_existing_policy && !display.duplicate.is_noop ? (
                <label className="pp-confirm">
                  <input
                    type="checkbox"
                    checked={confirmExistingUpdate}
                    onChange={(event) => setConfirmExistingUpdate(event.target.checked)}
                  />
                  Confirm update to existing policy {display.duplicate.existing_policy_number || display.duplicate.existing_policy_id}
                </label>
              ) : null}
              {diffRows.length ? (
                <div className="pp-table-wrap">
                  <table className="pp-diff-table">
                    <thead>
                      <tr>
                        <th>Field</th>
                        <th>Database</th>
                        <th>Extracted</th>
                        <th>Edited</th>
                      </tr>
                    </thead>
                    <tbody>
                      {diffRows.map((row) => (
                        <tr key={row.field}>
                          <td data-label="Field">{row.label}</td>
                          <td data-label="Database">{row.database_value || "—"}</td>
                          <td data-label="Extracted">{row.extracted_value || "—"}</td>
                          <td data-label="Edited">{row.edited_value || "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
            </section>
          ) : null}

          {relatedPolicies.length ? (
            <section className="pp-review-section">
              <div className="pp-section-heading"><h3>Related policies</h3></div>
              <div className="pp-queue-group">
                {relatedPolicies.map((item) => (
                  <label className="pp-queue-row" key={item.policy_id}>
                    <input
                      type="radio"
                      name="related_policy"
                      checked={relatedPolicyId === item.policy_id}
                      onChange={() => {
                        setRelatedPolicyId(item.policy_id);
                        setRelationshipType(item.relationship_type);
                        markDirty();
                      }}
                    />
                    <span>
                      <strong>{item.policy_number || item.policy_id}</strong>
                      <p className="pp-summary">{item.relationship_label} · {item.insured_name} · {item.carrier_name} · {item.score_percent}</p>
                    </span>
                  </label>
                ))}
              </div>
            </section>
          ) : null}

          <section className="pp-review-section">
            <div className="pp-section-heading"><h3>Policy fields</h3></div>
            <div className="pp-collection-grid">
              {editableFields.map((field) => (
                <label className="pp-field" key={field.name}>
                  {field.label}
                  {field.confidence ? <span className="pp-confidence">{field.confidence}</span> : null}
                  <input
                    type={field.input_type === "date" ? "date" : "text"}
                    value={policyValues[field.name] ?? field.value}
                    disabled={busy}
                    onChange={(event) => {
                      setPolicyValues((current) => ({ ...current, [field.name]: event.target.value }));
                      markDirty();
                    }}
                  />
                  {field.error ? <span className="pp-field-error">{field.error}</span> : null}
                  {field.evidence_snippet ? <span className="pp-summary">{field.evidence_snippet}</span> : null}
                </label>
              ))}
            </div>
          </section>

          {renderCollection("vehicles", "Vehicles", vehicleRows, display.vehicle_editor)}
          {renderCollection("drivers", "Drivers", driverRows, display.driver_editor)}
          {renderCollection("coverages", "Coverages", coverageRows, display.coverage_editor)}
          {renderCollection("interests", "Additional interests", interestRows, display.interest_editor)}

          {repairNotes.length ? (
            <section className="pp-review-section">
              <div className="pp-section-heading"><h3>Repair notes</h3></div>
              <ul>{repairNotes.map((note) => <li key={note}>{note}</li>)}</ul>
            </section>
          ) : null}
        </section>
      </div>
    </div>
  );
}

export function ProcessPoliciesReviewPage() {
  const { jobUuid = "" } = useParams();
  const [searchParams] = useSearchParams();
  const confidence = searchParams.get("confidence") || "";
  const navigate = useNavigate();
  const redirected = useRef(false);

  const reviewQuery = useQuery({
    queryKey: ["process-policies", "review", jobUuid, confidence],
    queryFn: ({ signal }) => getProcessPoliciesReview(jobUuid, confidence, signal),
    enabled: Boolean(jobUuid),
  });

  const authenticationError =
    reviewQuery.error instanceof ApiError && reviewQuery.error.status === 401
      ? reviewQuery.error
      : undefined;
  const forbiddenError =
    reviewQuery.error instanceof ApiError && reviewQuery.error.status === 403
      ? reviewQuery.error
      : undefined;
  const notFoundError =
    reviewQuery.error instanceof ApiError && reviewQuery.error.status === 404
      ? reviewQuery.error
      : undefined;

  useEffect(() => {
    if (!redirected.current && authenticationError) {
      redirected.current = true;
      redirectToSignIn();
    }
  }, [authenticationError]);

  if (authenticationError) {
    return <RouteState title="Your session has ended." message="Sign in again to reopen this review." reference={authenticationError.correlationId} />;
  }
  if (forbiddenError) {
    return <RouteState title="You cannot open this review." message="Your account does not have policy write access." reference={forbiddenError.correlationId} />;
  }
  if (notFoundError) {
    return <RouteState title="Review not found." message="Return to Process Policies and choose another job." action={{ label: "Back to queue", onClick: () => void navigate("/policies/process") }} />;
  }

  const data = reviewQuery.data?.data;

  return (
    <main id="main-content" className="pp-page pp-review-page" tabIndex={-1}>
      <nav className="pp-breadcrumb" aria-label="Breadcrumb">
        <Link to="/policies/process">Process Policies</Link>
        <span>/</span>
        <Link to={`/policies/process/jobs/${jobUuid}`}>Job</Link>
        <span>/</span>
        <span>Review</span>
      </nav>

      {reviewQuery.isPending ? <div className="pp-skeleton" aria-hidden="true"><span /><span /><span /></div> : null}
      {reviewQuery.isError ? (
        <section className="pp-section-error" aria-live="polite">
          <p>The review could not be loaded.</p>
          <button type="button" className="secondary-action" onClick={() => void reviewQuery.refetch()}>Retry</button>
        </section>
      ) : null}

      {data ? <ReviewWorkbench key={jobUuid} jobUuid={jobUuid} initial={data} /> : null}
    </main>
  );
}
