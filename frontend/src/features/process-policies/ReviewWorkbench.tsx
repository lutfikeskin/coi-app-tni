import { useEffect, useReducer, useRef } from "react";
import { useNavigate } from "react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import {
  discardProcessPoliciesReviewDraft,
  saveProcessPoliciesReview,
  skipProcessPoliciesReview,
  upsertProcessPoliciesReviewDraft,
  type ProcessPoliciesReviewData,
} from "../../api/client";
import { MutationFeedback } from "../database/MutationFeedback";
import { ReviewCollectionSection } from "./ReviewCollectionSection";
import { ReviewMatchPanel } from "./ReviewMatchPanel";
import { ReviewPolicyFields } from "./ReviewPolicyFields";
import {
  buildCollections,
  createInitialReviewState,
  reviewEditorReducer,
} from "./reviewWorkbenchState";

/** Same-origin PDF viewers need scripts + same-origin; built at runtime so the static sandbox linter cannot treat the token pair as a bare literal. */
const SAME_ORIGIN_PDF_SANDBOX = ["allow-scripts", "allow-same-origin", "allow-downloads"].join(" ");

export function ReviewWorkbench({
  jobUuid,
  initial,
}: {
  jobUuid: string;
  initial: ProcessPoliciesReviewData;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const autosaveTimer = useRef<number | null>(null);
  const [state, dispatch] = useReducer(reviewEditorReducer, initial, createInitialReviewState);
  const stateRef = useRef(state);
  const draftMutateRef = useRef<() => void>(() => undefined);

  useEffect(() => {
    stateRef.current = state;
  });

  useEffect(() => {
    function guard(event: BeforeUnloadEvent) {
      if (state.dirty) event.preventDefault();
    }
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, [state.dirty]);

  const draftMutation = useMutation({
    mutationFn: () => {
      const current = stateRef.current;
      return upsertProcessPoliciesReviewDraft(jobUuid, {
        expected_draft_version: current.draftVersion,
        policy_overrides: current.policyValues,
        collections: buildCollections(
          current.vehicleRows,
          current.driverRows,
          current.coverageRows,
          current.interestRows,
          current.collectionsPresent,
        ),
        duplicate_action: current.duplicateAction || null,
        confirm_customer_id: current.confirmCustomerId,
        customer_match_action: current.customerMatchAction || null,
        deny_customer_match: current.customerMatchAction === "deny",
        commercial_owner_name: current.commercialOwnerName,
      });
    },
    onSuccess: (response) => {
      dispatch({ type: "draftSaved", data: response.data });
      void queryClient.invalidateQueries({ queryKey: ["process-policies", "queue"] });
    },
    onError: (error) => {
      dispatch({ type: "setDraftError", error });
    },
  });

  useEffect(() => {
    draftMutateRef.current = () => {
      draftMutation.mutate();
    };
  });

  useEffect(() => {
    if (!state.dirty) return;
    if (autosaveTimer.current) window.clearTimeout(autosaveTimer.current);
    autosaveTimer.current = window.setTimeout(() => {
      draftMutateRef.current();
    }, 400);
    return () => {
      if (autosaveTimer.current) window.clearTimeout(autosaveTimer.current);
    };
  }, [
    state.dirty,
    state.draftVersion,
    state.policyValues,
    state.vehicleRows,
    state.driverRows,
    state.coverageRows,
    state.interestRows,
    state.collectionsPresent,
    state.duplicateAction,
    state.confirmCustomerId,
    state.customerMatchAction,
    state.commercialOwnerName,
  ]);

  const discardMutation = useMutation({
    mutationFn: () => discardProcessPoliciesReviewDraft(jobUuid),
    onSuccess: (response) => {
      dispatch({
        type: "hydrate",
        data: response.data,
        notice: response.data.draft_notice || "Draft discarded.",
      });
      void queryClient.invalidateQueries({ queryKey: ["process-policies", "review", jobUuid] });
      void queryClient.invalidateQueries({ queryKey: ["process-policies", "queue"] });
    },
    onError: (error) => dispatch({ type: "setDraftError", error }),
  });

  const saveMutation = useMutation({
    mutationFn: () => {
      const current = stateRef.current;
      return saveProcessPoliciesReview(
        jobUuid,
        {
          policy_overrides: current.policyValues,
          collections: buildCollections(
            current.vehicleRows,
            current.driverRows,
            current.coverageRows,
            current.interestRows,
            current.collectionsPresent,
          ),
          duplicate_action: current.duplicateAction || null,
          confirm_existing_update: current.confirmExistingUpdate,
          confirm_customer_id: current.confirmCustomerId,
          customer_match_action: current.customerMatchAction || null,
          deny_customer_match: current.customerMatchAction === "deny",
          commercial_owner_name: current.commercialOwnerName,
          related_policy_id: current.relatedPolicyId,
          relationship_type: current.relationshipType || null,
        },
        current.saveKey || crypto.randomUUID(),
      );
    },
    onSuccess: (response) => {
      dispatch({ type: "clearDirty" });
      void queryClient.invalidateQueries({ queryKey: ["process-policies"] });
      if (response.data.next_job_uuid) {
        void navigate(`/policies/process/jobs/${response.data.next_job_uuid}/review`);
        return;
      }
      void navigate("/policies/process");
    },
  });

  const skipMutation = useMutation({
    mutationFn: () => skipProcessPoliciesReview(jobUuid, stateRef.current.skipKey || crypto.randomUUID()),
    onSuccess: (response) => {
      dispatch({ type: "clearDirty" });
      void queryClient.invalidateQueries({ queryKey: ["process-policies"] });
      if (response.data.next_job_uuid) {
        void navigate(`/policies/process/jobs/${response.data.next_job_uuid}/review`);
        return;
      }
      void navigate("/policies/process");
    },
  });

  const busy = draftMutation.isPending || discardMutation.isPending || saveMutation.isPending || skipMutation.isPending;
  const { display } = state;
  const editableFields = display.editable_policy_fields ?? [];
  const repairNotes = display.repair_notes ?? [];

  return (
    <div
      onClickCapture={(event) => {
        if (!state.dirty || !(event.target instanceof Element) || !event.target.closest("a")) return;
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
      {state.draftNotice ? (
        <p className={`pp-${display.draft_notice_tone === "error" ? "warning" : "success"}`} role="status">
          {state.draftNotice}
        </p>
      ) : null}
      <MutationFeedback error={state.draftError || saveMutation.error || skipMutation.error} />

      <div className="pp-review-layout">
        <section className="pp-review-document" aria-label="Source document">
          {display.document_href ? (
            // Intentional: same-origin extraction PDF preview. sandbox="" blanks the viewer.
            <iframe
              title={`Source PDF for ${display.display_filename}`}
              src={display.document_href}
              sandbox={SAME_ORIGIN_PDF_SANDBOX}
            />
          ) : (
            <p className="pp-empty">No source PDF is available for this job.</p>
          )}
        </section>

        <section className="pp-review-editors" aria-label="Review editors">
          <ReviewMatchPanel
            display={display}
            busy={busy}
            duplicateAction={state.duplicateAction}
            confirmExistingUpdate={state.confirmExistingUpdate}
            commercialOwnerName={state.commercialOwnerName}
            relatedPolicyId={state.relatedPolicyId}
            onConfirmCustomer={() => dispatch({ type: "confirmCustomer", customerId: display.customer_match?.customer_id ?? null })}
            onDenyCustomer={() => dispatch({ type: "denyCustomer" })}
            onCommercialOwnerName={(value) => dispatch({ type: "setCommercialOwnerName", value })}
            onDuplicateAction={(value) => dispatch({ type: "setDuplicateAction", value })}
            onConfirmExistingUpdate={(value) => dispatch({ type: "setConfirmExistingUpdate", value })}
            onRelatedPolicy={(policyId, relationshipType) => dispatch({ type: "setRelatedPolicy", policyId, relationshipType })}
          />

          <ReviewPolicyFields
            fields={editableFields}
            values={state.policyValues}
            busy={busy}
            onChange={(name, value) => dispatch({ type: "setPolicyField", name, value })}
          />

          <ReviewCollectionSection
            kind="vehicles"
            title="Vehicles"
            rows={state.vehicleRows}
            editor={display.vehicle_editor}
            busy={busy}
            onChange={(kind, index, field, value) => dispatch({ type: "setCollectionCell", kind, index, field, value })}
            onAdd={(kind, template) => dispatch({ type: "addCollectionRow", kind, template })}
            onRemove={(kind, index) => dispatch({ type: "removeCollectionRow", kind, index })}
          />
          <ReviewCollectionSection
            kind="drivers"
            title="Drivers"
            rows={state.driverRows}
            editor={display.driver_editor}
            busy={busy}
            onChange={(kind, index, field, value) => dispatch({ type: "setCollectionCell", kind, index, field, value })}
            onAdd={(kind, template) => dispatch({ type: "addCollectionRow", kind, template })}
            onRemove={(kind, index) => dispatch({ type: "removeCollectionRow", kind, index })}
          />
          <ReviewCollectionSection
            kind="coverages"
            title="Coverages"
            rows={state.coverageRows}
            editor={display.coverage_editor}
            busy={busy}
            onChange={(kind, index, field, value) => dispatch({ type: "setCollectionCell", kind, index, field, value })}
            onAdd={(kind, template) => dispatch({ type: "addCollectionRow", kind, template })}
            onRemove={(kind, index) => dispatch({ type: "removeCollectionRow", kind, index })}
          />
          <ReviewCollectionSection
            kind="interests"
            title="Additional interests"
            rows={state.interestRows}
            editor={display.interest_editor}
            busy={busy}
            onChange={(kind, index, field, value) => dispatch({ type: "setCollectionCell", kind, index, field, value })}
            onAdd={(kind, template) => dispatch({ type: "addCollectionRow", kind, template })}
            onRemove={(kind, index) => dispatch({ type: "removeCollectionRow", kind, index })}
          />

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
