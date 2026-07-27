import { useEffect, useId, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  ApiError,
  cancelProcessPoliciesJob,
  getProcessPoliciesOptions,
  getProcessPoliciesQueue,
  getProcessPoliciesRuns,
  retryProcessPoliciesJob,
  saveExtractedProcessPoliciesJob,
  uploadProcessPoliciesDocuments,
  type ProcessPoliciesQueueRow,
} from "../../api/client";
import { redirectToSignIn } from "../../app/auth";
import { RouteState } from "../../app/RouteState";
import { ProcessPoliciesQueueSection } from "./ProcessPoliciesQueueSection";
import { ProcessPoliciesRunsSection } from "./ProcessPoliciesRunsSection";
import { ProcessPoliciesUploadSection } from "./ProcessPoliciesUploadSection";

function SectionError({ title, error, retry }: { title: string; error: unknown; retry: () => void }) {
  const reference = error instanceof ApiError ? error.correlationId : undefined;
  return (
    <section className="pp-section-error" aria-live="polite">
      <strong>{title}</strong>
      <span>Try again. {reference ? `Reference: ${reference}` : ""}</span>
      <button type="button" className="secondary-action" onClick={retry}>Retry</button>
    </section>
  );
}

export function ProcessPoliciesPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const redirected = useRef(false);
  const uploadKey = useRef(crypto.randomUUID());
  const fileInputId = useId();
  const [files, setFiles] = useState<File[]>([]);
  const [policyType, setPolicyType] = useState("commercial_auto");
  const [forceRefresh, setForceRefresh] = useState(false);
  const [uploadNotice, setUploadNotice] = useState("");
  const page = Math.max(1, Number(searchParams.get("page") || "1") || 1);

  const options = useQuery({
    queryKey: ["process-policies", "options"],
    queryFn: ({ signal }) => getProcessPoliciesOptions(signal),
  });
  const queue = useQuery({
    queryKey: ["process-policies", "queue"],
    queryFn: ({ signal }) => getProcessPoliciesQueue(signal),
    refetchInterval: (query) => (query.state.data?.data.poll ? 2000 : false),
  });
  const runs = useQuery({
    queryKey: ["process-policies", "runs", page],
    queryFn: ({ signal }) => getProcessPoliciesRuns(page, signal),
  });

  const upload = useMutation({
    mutationFn: () =>
      uploadProcessPoliciesDocuments(files, {
        requestedPolicyType: policyType,
        forceRefresh,
        idempotencyKey: uploadKey.current,
      }),
    onSuccess: (response) => {
      uploadKey.current = crypto.randomUUID();
      setFiles([]);
      const { uploaded_count, error_count, job_uuids } = response.data;
      setUploadNotice(
        error_count
          ? `Uploaded ${uploaded_count} document(s); ${error_count} failed.`
          : `Uploaded ${uploaded_count} document(s).`,
      );
      void queryClient.invalidateQueries({ queryKey: ["process-policies", "queue"] });
      if (uploaded_count === 1 && error_count === 0 && job_uuids[0]) {
        void navigate(`/policies/process/jobs/${job_uuids[0]}`);
      }
    },
  });

  const cancel = useMutation({
    mutationFn: (jobUuid: string) => cancelProcessPoliciesJob(jobUuid),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["process-policies", "queue"] }),
  });
  const retry = useMutation({
    mutationFn: (jobUuid: string) => retryProcessPoliciesJob(jobUuid, crypto.randomUUID()),
    onSuccess: (response) => {
      void queryClient.invalidateQueries({ queryKey: ["process-policies", "queue"] });
      void navigate(`/policies/process/jobs/${response.data.job_uuid}`);
    },
  });
  const saveExtracted = useMutation({
    mutationFn: ({
      row,
      confirmed,
    }: {
      row: ProcessPoliciesQueueRow;
      confirmed: boolean;
    }) =>
      saveExtractedProcessPoliciesJob(
        row.job_uuid,
        {
          duplicate_action: row.decision?.has_existing_policy ? "update_existing" : undefined,
          confirm_existing_update: confirmed,
        },
        row.decision?.save_idempotency_key || crypto.randomUUID(),
      ),
    onSuccess: (response) => {
      void queryClient.invalidateQueries({ queryKey: ["process-policies", "queue"] });
      if (response.data.next_job_uuid) {
        void navigate(`/policies/process/jobs/${response.data.next_job_uuid}`);
      }
    },
  });

  const errors = [options.error, queue.error, runs.error, upload.error, cancel.error, retry.error, saveExtracted.error];
  const authenticationError = errors.find((error) => error instanceof ApiError && error.status === 401) as ApiError | undefined;
  const forbiddenError = errors.find((error) => error instanceof ApiError && error.status === 403) as ApiError | undefined;

  useEffect(() => {
    if (!redirected.current && authenticationError) {
      redirected.current = true;
      redirectToSignIn();
    }
  }, [authenticationError]);

  if (authenticationError) {
    return <RouteState title="Your session has ended." message="Sign in again to reopen Process Policies." reference={authenticationError.correlationId} />;
  }
  if (forbiddenError) {
    return <RouteState title="You cannot process policies." message="Your account does not have policy write access." reference={forbiddenError.correlationId} />;
  }

  const optionsData = options.data?.data;
  const queueData = queue.data?.data;
  const runsData = runs.data?.data;
  const busy = upload.isPending || cancel.isPending || retry.isPending || saveExtracted.isPending;

  return (
    <main id="main-content" className="pp-page" tabIndex={-1}>
      <nav className="pp-breadcrumb" aria-label="Breadcrumb">
        <Link to="/">Workspace</Link>
        <span>/</span>
        <span>Process Policies</span>
      </nav>
      <header className="pp-page-header">
        <div>
          <p>Workflow</p>
          <h1>Process Policies</h1>
          <span>Upload PDFs, monitor durable extraction jobs, and save ready documents.</span>
        </div>
        <div className="pp-header-actions">
          <Link className="secondary-action" to="/policies/process/manual">Manual entry</Link>
          <button
            type="button"
            className="secondary-action"
            onClick={() => {
              void Promise.all([
                options.refetch(),
                queue.refetch(),
                runs.refetch(),
              ]);
            }}
          >
            Refresh
          </button>
        </div>
      </header>

      {options.isError ? <SectionError title="Upload options unavailable" error={options.error} retry={() => void options.refetch()} /> : null}
      {optionsData ? (
        <ProcessPoliciesUploadSection
          optionsData={optionsData}
          fileInputId={fileInputId}
          files={files}
          policyType={policyType}
          forceRefresh={forceRefresh}
          uploadNotice={uploadNotice}
          busy={busy}
          uploadPending={upload.isPending}
          uploadError={upload.isError ? upload.error : null}
          onFiles={setFiles}
          onPolicyType={setPolicyType}
          onForceRefresh={setForceRefresh}
          onSubmit={() => upload.mutate()}
        />
      ) : options.isPending ? (
        <div className="pp-skeleton" aria-hidden="true"><span /><span /><span /></div>
      ) : null}

      {queue.isError ? <SectionError title="Queue unavailable" error={queue.error} retry={() => void queue.refetch()} /> : null}
      {queueData ? (
        <ProcessPoliciesQueueSection
          queueData={queueData}
          busy={busy}
          onCancel={(jobUuid) => cancel.mutate(jobUuid)}
          onRetry={(jobUuid) => retry.mutate(jobUuid)}
          onSave={(target, confirmed) => saveExtracted.mutate({ row: target, confirmed })}
        />
      ) : queue.isPending ? (
        <div className="pp-skeleton" aria-hidden="true"><span /><span /></div>
      ) : null}

      {runs.isError ? <SectionError title="Extraction history unavailable" error={runs.error} retry={() => void runs.refetch()} /> : null}
      {runsData ? (
        <ProcessPoliciesRunsSection
          runsData={runsData}
          page={page}
          onPageChange={(nextPage) =>
            setSearchParams((current) => {
              const next = new URLSearchParams(current);
              next.set("page", String(nextPage));
              return next;
            })
          }
        />
      ) : null}
    </main>
  );
}
