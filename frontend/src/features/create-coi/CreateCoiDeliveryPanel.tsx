import { useState } from "react";
import { useMutation } from "@tanstack/react-query";

import {
  ApiError,
  confirmCoiGmailDrafts,
  createCoiGmailDraft,
  discardCoiGmailDrafts,
  prepareCoiGmailDrafts,
  reconcileCoiGmailDraft,
} from "../../api/client";
import type { CoiJobData, CoiJobGmailData, CoiPreviewArtifactData, CoiValidationData } from "../../api/schema.generated";

const SAME_ORIGIN_PDF_SANDBOX = ["allow-scripts", "allow-same-origin", "allow-downloads"].join(" ");

type Props = {
  preview: CoiPreviewArtifactData | null;
  previewValidation: CoiValidationData | null;
  previewPending: boolean;
  job: CoiJobData | null;
  generatePending: boolean;
  generateError: string;
  onGenerate: () => void;
  onJobGmail: (gmail: CoiJobGmailData) => void;
  onBatchUuid: (batchUuid: string) => void;
};

export function CreateCoiDeliveryPanel({
  preview,
  previewValidation,
  previewPending,
  job,
  generatePending,
  generateError,
  onGenerate,
  onJobGmail,
  onBatchUuid,
}: Props) {
  const [recipient, setRecipient] = useState(job?.gmail?.single?.default_recipient ?? "");
  const gmail = job?.gmail ?? null;

  const draftMutation = useMutation({
    mutationFn: async () => {
      if (!job) throw new Error("Generate a certificate before creating a Gmail draft.");
      return createCoiGmailDraft(job.job_uuid, {
        recipient,
        allow_blank_recipient: !recipient.trim(),
      });
    },
    onSuccess: (response) => onJobGmail(response.data),
  });

  const reconcileMutation = useMutation({
    mutationFn: async (operationUuid: string) => {
      if (!job) throw new Error("Missing job.");
      return reconcileCoiGmailDraft(job.job_uuid, { operation_uuid: operationUuid });
    },
    onSuccess: (response) => onJobGmail(response.data),
  });

  const prepareMutation = useMutation({
    mutationFn: async () => {
      if (!job) throw new Error("Missing job.");
      return prepareCoiGmailDrafts(job.job_uuid);
    },
    onSuccess: (response) => {
      onBatchUuid(response.data.batch_uuid);
      onJobGmail(response.data.gmail);
    },
  });

  const confirmMutation = useMutation({
    mutationFn: async () => {
      if (!job?.gmail?.bulk?.batch_uuid) throw new Error("Prepare a batch first.");
      return confirmCoiGmailDrafts(job.job_uuid, { batch_uuid: job.gmail.bulk.batch_uuid });
    },
    onSuccess: (response) => onJobGmail(response.data),
  });

  const discardMutation = useMutation({
    mutationFn: async () => {
      if (!job?.gmail?.bulk?.batch_uuid) throw new Error("No prepared batch to discard.");
      return discardCoiGmailDrafts(job.job_uuid, { batch_uuid: job.gmail.bulk.batch_uuid });
    },
    onSuccess: (response) => {
      onBatchUuid("");
      onJobGmail(response.data);
    },
  });

  const mutationError =
    draftMutation.error ||
    reconcileMutation.error ||
    prepareMutation.error ||
    confirmMutation.error ||
    discardMutation.error;

  return (
    <section className="create-coi-delivery" aria-labelledby="coi-delivery-heading">
      <div className="create-coi-delivery-actions create-coi-panel">
        <h2 id="coi-delivery-heading">Preview &amp; generate</h2>
        <button
          type="button"
          className="primary-action"
          disabled={generatePending}
          onClick={onGenerate}
        >
          {generatePending ? "Generating…" : job?.is_bulk ? "Generate ZIP package" : "Generate PDF"}
        </button>
        {generateError ? <p className="create-coi-warning" role="alert">{generateError}</p> : null}
        {job?.artifact_ready ? (
          <div className="create-coi-job-result" role="status">
            <p>
              {job.is_bulk ? "Certificate package generated." : "Certificate generated."}{" "}
              {job.filename ? <strong>{job.filename}</strong> : null}
            </p>
            <div className="create-coi-job-links">
              {job.download_href ? (
                <a className="primary-action" href={job.download_href}>
                  {job.is_bulk ? "Download ZIP" : "Download PDF"}
                </a>
              ) : null}
              {job.preview_href ? <a href={job.preview_href}>Open generated preview</a> : null}
            </div>
            {(job.warnings ?? []).length ? (
              <ul className="create-coi-warnings">
                {job.warnings?.map((warning) => (
                  <li key={warning}>{warning}</li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}
      </div>

      <div className="create-coi-preview-panel create-coi-panel" id="create-coi-preview-panel">
        <h2>Certificate preview</h2>
        {previewPending ? <p className="create-coi-help">Updating preview…</p> : null}
        {previewValidation && !previewValidation.ok ? (
          <div className="create-coi-warning" role="status">
            <p>Preview could not be refreshed.</p>
            <ul>
              {(previewValidation.errors ?? []).map((error) => (
                <li key={error}>{error}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {preview?.artifact_href ? (
          // Intentional: same-origin draft PDF preview. sandbox="" blanks the viewer.
          <iframe
            title={`Certificate preview ${preview.filename}`}
            src={preview.artifact_href}
            sandbox={SAME_ORIGIN_PDF_SANDBOX}
          />
        ) : (
          <p className="create-coi-help">Select a holder and insured to view the certificate preview.</p>
        )}
      </div>

      {job?.artifact_ready ? (
        <div className="create-coi-panel" aria-labelledby="coi-gmail-heading">
          <h2 id="coi-gmail-heading">Gmail delivery</h2>
          <p className="create-coi-help">{gmail?.status_label || "Gmail status unavailable."}</p>
          {gmail?.disabled_reason ? <p className="create-coi-warning">{gmail.disabled_reason}</p> : null}
          {gmail?.error ? <p className="create-coi-warning" role="alert">{gmail.error}</p> : null}
          {mutationError instanceof ApiError ? (
            <p className="create-coi-warning" role="alert">{mutationError.message}</p>
          ) : null}

          {gmail?.single && gmail.connected ? (
            <div className="create-coi-gmail-single">
              {gmail.single.show_recipient_field ? (
                <label>
                  Recipient
                  <input value={recipient} onChange={(event) => setRecipient(event.target.value)} />
                </label>
              ) : null}
              {gmail.single.show_create_form ? (
                <button
                  type="button"
                  className="primary-action"
                  disabled={draftMutation.isPending}
                  onClick={() => draftMutation.mutate()}
                >
                  {draftMutation.isPending ? "Working…" : gmail.single.create_button_label}
                </button>
              ) : null}
              {gmail.single.show_reconcile_form && gmail.single.current ? (
                <button
                  type="button"
                  disabled={reconcileMutation.isPending}
                  onClick={() => reconcileMutation.mutate(gmail.single!.current!.operation_uuid)}
                >
                  Reconcile draft status
                </button>
              ) : null}
              {gmail.single.current ? (
                <p role="status">
                  {gmail.single.current.status_label}
                  {gmail.single.current.provider_url ? (
                    <>
                      {" "}
                      <a href={gmail.single.current.provider_url} target="_blank" rel="noreferrer">
                        Open in Gmail
                      </a>
                    </>
                  ) : null}
                </p>
              ) : null}
            </div>
          ) : null}

          {gmail?.is_bulk && gmail.connected ? (
            <div className="create-coi-gmail-bulk">
              {!gmail.bulk?.prepared ? (
                <button
                  type="button"
                  className="primary-action"
                  disabled={prepareMutation.isPending}
                  onClick={() => prepareMutation.mutate()}
                >
                  {prepareMutation.isPending ? "Preparing…" : "Prepare Gmail drafts"}
                </button>
              ) : (
                <div className="create-coi-job-links">
                  <button
                    type="button"
                    className="primary-action"
                    disabled={confirmMutation.isPending || Boolean(gmail.bulk?.all_done)}
                    onClick={() => confirmMutation.mutate()}
                  >
                    {confirmMutation.isPending ? "Confirming…" : "Confirm prepared drafts"}
                  </button>
                  <button type="button" disabled={discardMutation.isPending} onClick={() => discardMutation.mutate()}>
                    Discard batch
                  </button>
                </div>
              )}
              {(gmail.bulk?.skipped_holders ?? []).length ? (
                <p className="create-coi-help">
                  Skipped holders without valid email: {gmail.bulk?.skipped_holders?.join(", ")}
                </p>
              ) : null}
              {(gmail.bulk?.rows ?? []).length ? (
                <ul className="create-coi-validation">
                  {gmail.bulk?.rows?.map((row) => (
                    <li key={row.operation_uuid}>
                      {row.holder_name}: {row.status_label}
                      {row.recipient_display ? ` → ${row.recipient_display}` : ""}
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
