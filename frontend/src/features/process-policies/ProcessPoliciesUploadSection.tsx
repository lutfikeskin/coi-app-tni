import { ApiError } from "../../api/client";
import type { ProcessPoliciesOptionsData } from "../../api/schema.generated";

type Props = {
  optionsData: ProcessPoliciesOptionsData;
  fileInputId: string;
  files: File[];
  policyType: string;
  forceRefresh: boolean;
  uploadNotice: string;
  busy: boolean;
  uploadPending: boolean;
  uploadError: unknown;
  onFiles: (files: File[]) => void;
  onPolicyType: (value: string) => void;
  onForceRefresh: (value: boolean) => void;
  onSubmit: () => void;
};

export function ProcessPoliciesUploadSection({
  optionsData,
  fileInputId,
  files,
  policyType,
  forceRefresh,
  uploadNotice,
  busy,
  uploadPending,
  uploadError,
  onFiles,
  onPolicyType,
  onForceRefresh,
  onSubmit,
}: Props) {
  return (
    <section className="pp-upload" aria-labelledby="pp-upload-heading">
      <div className="pp-section-heading">
        <h2 id="pp-upload-heading">Upload &amp; extract</h2>
        <p>{optionsData.note}</p>
      </div>
      {!optionsData.extraction_enabled ? (
        <p className="pp-warning" role="status">Durable web upload is disabled.</p>
      ) : (
        <form
          className="pp-upload-form"
          onSubmit={(event) => {
            event.preventDefault();
            if (!files.length) return;
            onSubmit();
          }}
        >
          <label className="pp-field" htmlFor={fileInputId}>
            PDF documents
            <input
              id={fileInputId}
              type="file"
              accept="application/pdf,.pdf"
              multiple
              onChange={(event) => onFiles(Array.from(event.target.files ?? []))}
            />
          </label>
          <label className="pp-field">
            Policy type
            <select value={policyType} onChange={(event) => onPolicyType(event.target.value)}>
              {optionsData.policy_type_options.map((option) => (
                <option key={option.value || "auto"} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <label className="pp-confirm">
            <input
              type="checkbox"
              checked={forceRefresh}
              onChange={(event) => onForceRefresh(event.target.checked)}
            />
            Force refresh extraction cache
          </label>
          {files.length ? <p className="pp-summary">{files.length} file(s) selected</p> : null}
          {uploadNotice ? <p className="pp-success" role="status">{uploadNotice}</p> : null}
          {uploadError ? (
            <p className="pp-error-text" role="alert">
              {uploadError instanceof ApiError ? uploadError.message : "Upload failed."}
            </p>
          ) : null}
          <button type="submit" className="primary-action" disabled={busy || !files.length}>
            {uploadPending ? "Uploading…" : "Start extraction"}
          </button>
        </form>
      )}
    </section>
  );
}
