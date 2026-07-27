import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router";

import {
  ApiError,
  generateCoiCertificate,
  getCoiJob,
  getCoiWorkspace,
  previewCoiCertificate,
  refreshCoiCompose,
  searchCoiHolders,
  validateCoiCompose,
} from "../../api/client";
import type {
  CoiComposeCoverageInput,
  CoiComposeData,
  CoiComposeRefreshRequest,
  CoiDeliveryRequest,
  CoiJobData,
  CoiJobGmailData,
  CoiPreviewArtifactData,
  CoiValidationData,
  CoiWorkspaceData,
} from "../../api/schema.generated";
import { redirectToSignIn } from "../../app/auth";
import { RouteState } from "../../app/RouteState";
import { CreateCoiDeliveryPanel } from "./CreateCoiDeliveryPanel";

function holdersFromParams(params: URLSearchParams): string[] {
  return params.getAll("holder").map((value) => value.trim()).filter(Boolean);
}

function coverageFromCompose(compose: CoiComposeData): CoiComposeCoverageInput {
  const custom: Record<string, string> = {};
  for (const field of compose.gl_custom_fields ?? []) {
    custom[field.name] = field.value;
  }
  return {
    has_general_liability: Boolean(compose.has_general_liability),
    gl_limits_preset: compose.gl_limits_preset ?? "$2,000,000",
    gl_occurrence_limit: custom.gl_occurrence_limit ?? "",
    gl_fire_damage_limit: custom.gl_fire_damage_limit ?? "",
    gl_med_exp_limit: custom.gl_med_exp_limit ?? "",
    gl_personal_adv_limit: custom.gl_personal_adv_limit ?? "",
    gl_general_aggregate: custom.gl_general_aggregate ?? "",
    gl_products_aggregate: custom.gl_products_aggregate ?? "",
    has_auto_liability: Boolean(compose.has_auto_liability),
    liability_limit: compose.liability_limit ?? "",
    has_cargo: Boolean(compose.has_cargo),
    cargo_limit: compose.cargo_limit ?? "",
    cargo_deductible: compose.cargo_deductible ?? "",
    has_reefer: Boolean(compose.has_reefer),
    reefer_limit: compose.reefer_limit ?? "",
    reefer_deductible: compose.reefer_deductible ?? "",
    comp_deductible: compose.comp_deductible ?? "",
    coll_deductible: compose.coll_deductible ?? "",
  };
}

function refreshPayload(
  workspace: CoiWorkspaceData,
  compose: CoiComposeData,
  extras: Partial<CoiComposeRefreshRequest> = {},
): CoiComposeRefreshRequest {
  const policyId = workspace.selected_policy_id;
  if (policyId == null) {
    throw new Error("A policy is required before refreshing compose state.");
  }
  return {
    policy_id: policyId,
    mode: workspace.mode,
    coi_type: workspace.coi_type,
    holders: workspace.selected_holder_names ?? [],
    vehicle_ids: (compose.vehicles ?? []).filter((item) => item.selected).map((item) => item.id),
    coverage: coverageFromCompose(compose),
    description: compose.description ?? "",
    description_dirty: Boolean(compose.description_dirty),
    desc_font_size: compose.desc_font_size ?? 8,
    insured_name: compose.insured_name ?? "",
    insured_address: compose.insured_address ?? "",
    insured_city: compose.insured_city ?? "",
    insured_state_code: compose.insured_state_code ?? "",
    insured_zip: compose.insured_zip ?? "",
    carrier_name: compose.carrier_name ?? "",
    naic_number: compose.naic_number ?? "",
    holder_name: compose.holder_name ?? "",
    holder_address: compose.holder_address ?? "",
    holder_city: compose.holder_city ?? "",
    holder_state: compose.holder_state ?? "",
    holder_zip: compose.holder_zip ?? "",
    holder_email: compose.holder_email ?? "",
    ...extras,
  };
}

function deliveryPayload(
  workspace: CoiWorkspaceData,
  compose: CoiComposeData,
  coiType: string,
): CoiDeliveryRequest {
  const base = refreshPayload(workspace, compose, { coi_type: coiType });
  return {
    policy_id: base.policy_id,
    mode: base.mode,
    coi_type: base.coi_type,
    holders: base.holders,
    vehicle_ids: base.vehicle_ids,
    coverage: base.coverage,
    description: base.description,
    desc_font_size: base.desc_font_size ?? 8,
    insured_name: base.insured_name,
    insured_address: base.insured_address,
    insured_city: base.insured_city,
    insured_state_code: base.insured_state_code,
    insured_zip: base.insured_zip,
    carrier_name: base.carrier_name,
    naic_number: base.naic_number,
    holder_name: base.holder_name,
    holder_address: base.holder_address,
    holder_city: base.holder_city,
    holder_state: base.holder_state,
    holder_zip: base.holder_zip,
    holder_email: base.holder_email,
  };
}

export function CreateCoiPage() {
  const queryClient = useQueryClient();
  const redirected = useRef(false);
  const [searchParams, setSearchParams] = useSearchParams();
  const [policyQuery, setPolicyQuery] = useState(searchParams.get("query") ?? "");
  const [holderQuery, setHolderQuery] = useState("");
  const [draft, setDraft] = useState<{ key: string; compose: CoiComposeData; coiType: string } | null>(null);
  const [dirty, setDirty] = useState(false);
  const [validation, setValidation] = useState<CoiValidationData | null>(null);
  const [message, setMessage] = useState("");
  const [preview, setPreview] = useState<CoiPreviewArtifactData | null>(null);
  const [previewValidation, setPreviewValidation] = useState<CoiValidationData | null>(null);
  const [generatedJob, setGeneratedJob] = useState<CoiJobData | null>(null);
  const [generateError, setGenerateError] = useState("");

  const policyIdParam = searchParams.get("policy_id");
  const policyId = policyIdParam ? Number(policyIdParam) : null;
  const mode = searchParams.get("mode") === "bulk" ? "bulk" : "single";
  const holders = useMemo(() => holdersFromParams(searchParams), [searchParams]);
  const jobUuid = (searchParams.get("job") || "").trim();
  const batchUuid = (searchParams.get("batch") || "").trim();
  const workspaceKey = `${policyId ?? "none"}|${mode}|${holders.join("|")}|${searchParams.get("query") ?? ""}`;

  const workspaceQuery = useQuery({
    queryKey: ["coi", "workspace", policyId, mode, holders.join("|"), searchParams.get("query") ?? ""],
    queryFn: ({ signal }) =>
      getCoiWorkspace(
        {
          policyId,
          mode,
          query: searchParams.get("query") ?? "",
          holders,
          coiType: draft?.key === workspaceKey ? draft.coiType : "Additional Insured",
        },
        signal,
      ),
  });

  const workspace = workspaceQuery.data?.data;
  const compose =
    draft?.key === workspaceKey ? draft.compose : (workspace?.compose ?? null);
  const coiType =
    draft?.key === workspaceKey ? draft.coiType : (workspace?.coi_type ?? "Additional Insured");

  const holderSearch = useQuery({
    queryKey: ["coi", "holders", holderQuery, holders.join("|")],
    queryFn: ({ signal }) =>
      searchCoiHolders({ query: holderQuery, selectedHolders: holders }, signal),
    enabled: Boolean(workspaceQuery.data),
  });

  const refreshMutation = useMutation({
    mutationFn: (payload: CoiComposeRefreshRequest) => refreshCoiCompose(payload),
    onSuccess: (response) => {
      setDraft({ key: workspaceKey, compose: response.data.compose, coiType: response.data.coi_type });
      setDirty(true);
      setValidation(null);
    },
  });

  const validateMutation = useMutation({
    mutationFn: () => {
      if (!workspace?.selected_policy_id || !compose) {
        throw new Error("Select a policy and holder before validating.");
      }
      const payload = refreshPayload(workspace, compose, { coi_type: coiType });
      return validateCoiCompose({
        policy_id: payload.policy_id,
        coi_type: payload.coi_type,
        holders: payload.holders,
        vehicle_ids: payload.vehicle_ids,
        coverage: payload.coverage,
        description: payload.description,
        insured_name: payload.insured_name,
        insured_address: payload.insured_address,
        insured_city: payload.insured_city,
        insured_state_code: payload.insured_state_code,
        insured_zip: payload.insured_zip,
        carrier_name: payload.carrier_name,
        naic_number: payload.naic_number,
        holder_name: payload.holder_name,
        holder_address: payload.holder_address,
        holder_city: payload.holder_city,
        holder_state: payload.holder_state,
        holder_zip: payload.holder_zip,
        holder_email: payload.holder_email,
      });
    },
    onSuccess: (response) => {
      setValidation(response.data);
      setMessage(
        response.data.ok
          ? "Composition looks valid. Preview updates automatically; generate when ready."
          : "Fix the blocking validation errors before generating.",
      );
    },
  });

  const jobQuery = useQuery({
    queryKey: ["coi", "job", jobUuid, batchUuid],
    queryFn: ({ signal }) => getCoiJob(jobUuid, { batchUuid: batchUuid || undefined }, signal),
    enabled: Boolean(jobUuid),
  });

  const job =
    (jobUuid && jobQuery.data?.data) ||
    (generatedJob && (!jobUuid || generatedJob.job_uuid === jobUuid) ? generatedJob : null);

  const previewMutation = useMutation({
    mutationFn: () => {
      if (!workspace?.selected_policy_id || !compose || !(workspace.selected_holder_names ?? []).length) {
        throw new Error("Select a policy and holder before previewing.");
      }
      return previewCoiCertificate(deliveryPayload(workspace, compose, coiType), crypto.randomUUID());
    },
    onSuccess: (response) => {
      setPreviewValidation(response.data.validation);
      if (response.data.preview) {
        setPreview(response.data.preview);
      }
    },
  });

  const generateMutation = useMutation({
    mutationFn: () => {
      if (!workspace?.selected_policy_id || !compose) {
        throw new Error("Select a policy and holder before generating.");
      }
      return generateCoiCertificate(deliveryPayload(workspace, compose, coiType), crypto.randomUUID());
    },
    onSuccess: (response) => {
      setGenerateError("");
      setValidation(response.data.validation);
      const nextJob = response.data.job;
      if (!nextJob) return;
      setGeneratedJob(nextJob);
      setMessage(nextJob.is_bulk ? "Certificate package generated." : "Certificate generated.");
      setSearchParams((current) => {
        const next = new URLSearchParams(current);
        next.set("job", nextJob.job_uuid);
        next.delete("batch");
        return next;
      }, { replace: true });
    },
    onError: (error) => {
      const text = error instanceof ApiError ? error.message : "Generation failed.";
      setGenerateError(text);
      setMessage(text);
    },
  });

  useEffect(() => {
    if (!workspace?.selected_policy_id || !compose || !(workspace.selected_holder_names ?? []).length) {
      return;
    }
    const handle = window.setTimeout(() => {
      previewMutation.mutate();
    }, 650);
    return () => window.clearTimeout(handle);
    // Intentionally keyed on compose snapshot + holders/mode, not the mutation object.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspace?.selected_policy_id, workspaceKey, compose, coiType, mode]);

  const authenticationError =
    workspaceQuery.error instanceof ApiError && workspaceQuery.error.status === 401
      ? workspaceQuery.error
      : undefined;

  useEffect(() => {
    if (!redirected.current && authenticationError) {
      redirected.current = true;
      redirectToSignIn();
    }
  }, [authenticationError]);

  function updateParams(mutator: (next: URLSearchParams) => void) {
    setSearchParams((current) => {
      const next = new URLSearchParams(current);
      mutator(next);
      return next;
    }, { replace: true });
  }

  function selectPolicy(id: number) {
    if (dirty && !window.confirm("Discard unsaved certificate edits and switch policies?")) {
      return;
    }
    setDraft(null);
    setDirty(false);
    setValidation(null);
    updateParams((next) => {
      next.set("policy_id", String(id));
      next.delete("holder");
    });
  }

  function setMode(nextMode: "single" | "bulk") {
    if (dirty && !window.confirm("Changing mode may discard holder-specific draft edits. Continue?")) {
      return;
    }
    setDraft(null);
    setDirty(false);
    updateParams((next) => {
      if (nextMode === "single") next.delete("mode");
      else next.set("mode", "bulk");
      if (nextMode === "single") {
        const first = next.getAll("holder")[0];
        next.delete("holder");
        if (first) next.append("holder", first);
      }
    });
  }

  function toggleHolder(name: string) {
    updateParams((next) => {
      const current = next.getAll("holder");
      const exists = current.some((item) => item.toLowerCase() === name.toLowerCase());
      next.delete("holder");
      if (mode === "single") {
        if (!exists) next.append("holder", name);
        return;
      }
      const max = workspace?.max_bulk_holders ?? 25;
      let nextHolders: string[];
      if (exists) {
        nextHolders = current.filter((item) => item.toLowerCase() !== name.toLowerCase());
      } else if (current.length < max) {
        nextHolders = [...current, name];
      } else {
        setMessage(`Bulk generation is limited to ${max} holders.`);
        return;
      }
      for (const holder of nextHolders) next.append("holder", holder);
    });
    setDirty(true);
  }

  function patchCompose(patch: Partial<CoiComposeData>, refresh = false) {
    if (!compose || !workspace?.selected_policy_id) return;
    const next = { ...compose, ...patch };
    setDraft({ key: workspaceKey, compose: next, coiType });
    setDirty(true);
    setValidation(null);
    if (refresh) {
      refreshMutation.mutate(refreshPayload(workspace, next, { coi_type: coiType }));
    }
  }

  function onPolicySearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    updateParams((next) => {
      if (policyQuery.trim()) next.set("query", policyQuery.trim());
      else next.delete("query");
    });
  }

  if (authenticationError) {
    return (
      <RouteState
        title="Your session has ended."
        message="Sign in again to reopen Create COI."
        reference={authenticationError.correlationId}
      />
    );
  }

  if (workspaceQuery.isPending) {
    return <RouteState title="Loading Create COI…" message="Opening the composition workspace." />;
  }

  if (workspaceQuery.error || !workspace) {
    return (
      <RouteState
        title="Create COI could not be loaded."
        message="The composition workspace did not return. Try again."
        reference={workspaceQuery.error instanceof ApiError ? workspaceQuery.error.correlationId : undefined}
        action={{ label: "Try again", onClick: () => void workspaceQuery.refetch() }}
      />
    );
  }

  const policy = workspace.policy;
  const holderOptions = holderSearch.data?.data.options ?? workspace.holders ?? [];
  const notice = message || workspace.notice || "";

  return (
    <div className="create-coi-page">
      <div className="create-coi-breadcrumb" aria-label="Breadcrumb">
        <a href="/app">Workspace</a>
        <span aria-hidden="true">›</span>
        <span>Create COI</span>
      </div>
      <header className="create-coi-header">
        <div>
          <h1>Create COI</h1>
          <p>Compose certificate details, preview the PDF, generate downloads, and prepare Gmail drafts.</p>
        </div>
        <div className="create-coi-mode" role="group" aria-label="Certificate mode">
          {(workspace.mode_options ?? []).map((option) => (
            <button
              key={option.value}
              type="button"
              className={mode === option.value ? "is-active" : undefined}
              onClick={() => setMode(option.value === "bulk" ? "bulk" : "single")}
            >
              {option.label}
            </button>
          ))}
        </div>
      </header>

      {notice ? <p className="create-coi-notice" role="status">{notice}</p> : null}
      {workspace.missing_policy ? (
        <p className="create-coi-notice" role="alert">That policy was not found. Search again.</p>
      ) : null}

      <section className="create-coi-panel" aria-labelledby="coi-policy-heading">
        <h2 id="coi-policy-heading">Policy</h2>
        <form className="create-coi-search" onSubmit={onPolicySearch}>
          <label htmlFor="coi-policy-query">Search policies</label>
          <div className="create-coi-inline">
            <input
              id="coi-policy-query"
              value={policyQuery}
              onChange={(event) => setPolicyQuery(event.target.value)}
              placeholder="Policy number or insured name"
            />
            <button type="submit">Search</button>
          </div>
        </form>
        <ul className="create-coi-policy-list">
          {(workspace.search_results ?? []).map((item) => (
            <li key={item.id}>
              <button type="button" className={policy?.policy_id === item.id ? "is-selected" : undefined} onClick={() => selectPolicy(item.id)}>
                <strong>{item.policy_number}</strong>
                <span>{item.insured_name}</span>
                <small>{item.carrier_name || "No carrier"} · {item.status}</small>
              </button>
            </li>
          ))}
        </ul>
        {policy ? (
          <div className="create-coi-policy-context">
            <h3>{policy.policy_number}</h3>
            <p>{policy.insured_name}{policy.business_name ? ` · ${policy.business_name}` : ""}</p>
            <p>{policy.carrier_name || "No carrier"}{policy.naic_number ? ` · NAIC ${policy.naic_number}` : ""}</p>
            {!policy.eligible && policy.ineligible_reason ? <p className="create-coi-warning">{policy.ineligible_reason}</p> : null}
          </div>
        ) : (
          <p>Select a policy to begin composition.</p>
        )}
      </section>

      {policy && compose ? (
        <>
          <section className="create-coi-panel" aria-labelledby="coi-holders-heading">
            <h2 id="coi-holders-heading">Certificate holders</h2>
            <label htmlFor="coi-holder-query">Search holders</label>
            <input
              id="coi-holder-query"
              value={holderQuery}
              onChange={(event) => setHolderQuery(event.target.value)}
              placeholder="Company name or city"
            />
            <ul className="create-coi-holder-list">
              {holderOptions.map((holder) => {
                const selected = (workspace.selected_holder_names ?? []).some(
                  (name) => name.toLowerCase() === holder.name.toLowerCase(),
                );
                return (
                  <li key={holder.name}>
                    <button type="button" className={selected ? "is-selected" : undefined} onClick={() => toggleHolder(holder.name)}>
                      <strong>{holder.name}</strong>
                      <span>{holder.address_summary}</span>
                      {holder.email ? <small>{holder.email}</small> : null}
                    </button>
                  </li>
                );
              })}
            </ul>
            {(workspace.selected_holder_names ?? []).length === 0 ? <p>Select at least one holder.</p> : null}
          </section>

          <section className="create-coi-panel" aria-labelledby="coi-insured-heading">
            <h2 id="coi-insured-heading">Insured overlay</h2>
            <p className="create-coi-help">Edits apply to this certificate only and do not change the policy record.</p>
            <div className="create-coi-grid">
              {([
                ["insured_name", "Insured name"],
                ["insured_address", "Address"],
                ["insured_city", "City"],
                ["insured_state_code", "State"],
                ["insured_zip", "ZIP"],
                ["carrier_name", "Carrier"],
                ["naic_number", "NAIC"],
              ] as const).map(([key, label]) => (
                <label key={key}>
                  {label}
                  <input
                    value={String(compose[key] ?? "")}
                    onChange={(event) => patchCompose({ [key]: event.target.value })}
                  />
                </label>
              ))}
            </div>
          </section>

          <section className="create-coi-panel" aria-labelledby="coi-details-heading">
            <h2 id="coi-details-heading">Certificate details</h2>
            <label>
              Certificate type
              <select
                value={coiType}
                onChange={(event) => {
                  const nextType = event.target.value;
                  if (!compose || !workspace.selected_policy_id) return;
                  setDraft({ key: workspaceKey, compose, coiType: nextType });
                  refreshMutation.mutate(
                    refreshPayload(workspace, compose, { coi_type: nextType, reset_description: !compose.description_dirty }),
                  );
                }}
              >
                {(workspace.coi_type_options ?? []).map((option) => (
                  <option key={option.value} value={option.value}>{option.label}</option>
                ))}
              </select>
            </label>
            <label>
              Operations description
              <textarea
                rows={5}
                value={compose.description ?? ""}
                onChange={(event) => patchCompose({ description: event.target.value, description_dirty: true })}
              />
            </label>
            <button
              type="button"
              onClick={() => {
                if (!workspace.selected_policy_id) return;
                refreshMutation.mutate(
                  refreshPayload(workspace, compose, { reset_description: true, description_dirty: false, coi_type: coiType }),
                );
              }}
            >
              Reset description
            </button>
            <label>
              Description font size
              <select
                value={compose.desc_font_size ?? 8}
                onChange={(event) => patchCompose({ desc_font_size: Number(event.target.value) })}
              >
                {(workspace.desc_font_sizes ?? [6, 7, 8, 9, 10]).map((size) => (
                  <option key={size} value={size}>{size}</option>
                ))}
              </select>
            </label>
          </section>

          <section className="create-coi-panel" aria-labelledby="coi-coverage-heading">
            <h2 id="coi-coverage-heading">Coverage and vehicles</h2>
            <div className="create-coi-toggles">
              <label>
                <input
                  type="checkbox"
                  checked={Boolean(compose.has_general_liability)}
                  onChange={(event) =>
                    patchCompose({ has_general_liability: event.target.checked }, true)
                  }
                />
                General liability
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={Boolean(compose.has_auto_liability)}
                  onChange={(event) =>
                    patchCompose({ has_auto_liability: event.target.checked }, true)
                  }
                />
                Auto liability
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={Boolean(compose.has_cargo)}
                  disabled={Boolean(compose.cargo_disabled)}
                  onChange={(event) => patchCompose({ has_cargo: event.target.checked }, true)}
                />
                Cargo
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={Boolean(compose.has_reefer)}
                  disabled={!compose.has_cargo || Boolean(compose.cargo_disabled)}
                  onChange={(event) => patchCompose({ has_reefer: event.target.checked }, true)}
                />
                Reefer
              </label>
            </div>
            {compose.has_general_liability ? (
              <label>
                GL limits
                <select
                  value={compose.gl_limits_preset ?? "$2,000,000"}
                  onChange={(event) => patchCompose({ gl_limits_preset: event.target.value }, true)}
                >
                  {(workspace.gl_limits_options ?? []).map((option) => (
                    <option key={option} value={option}>{option}</option>
                  ))}
                </select>
              </label>
            ) : null}
            {compose.has_auto_liability ? (
              <label>
                Liability limit
                <input
                  value={compose.liability_limit ?? ""}
                  onChange={(event) => patchCompose({ liability_limit: event.target.value })}
                />
              </label>
            ) : null}
            {(compose.vehicles ?? []).length ? (
              <fieldset>
                <legend>Vehicles</legend>
                {(compose.vehicles ?? []).map((vehicle) => (
                  <label key={vehicle.id}>
                    <input
                      type="checkbox"
                      checked={Boolean(vehicle.selected)}
                      onChange={(event) => {
                        const vehicles = (compose.vehicles ?? []).map((item) =>
                          item.id === vehicle.id ? { ...item, selected: event.target.checked } : item,
                        );
                        patchCompose({ vehicles }, true);
                      }}
                    />
                    {vehicle.label}
                  </label>
                ))}
              </fieldset>
            ) : null}
          </section>

          <section className="create-coi-panel" aria-labelledby="coi-validation-heading">
            <h2 id="coi-validation-heading">Validation</h2>
            <button
              type="button"
              className="primary-action"
              disabled={validateMutation.isPending || !(workspace.selected_holder_names ?? []).length}
              onClick={() => validateMutation.mutate()}
            >
              {validateMutation.isPending ? "Validating…" : "Validate composition"}
            </button>
            {validation ? (
              <div className="create-coi-validation" role="status">
                <p>{validation.ok ? "No blocking errors." : "Blocking errors remain."}</p>
                {(validation.errors ?? []).length ? (
                  <ul>{validation.errors?.map((error) => <li key={error}>{error}</li>)}</ul>
                ) : null}
                {(validation.warnings ?? []).length ? (
                  <ul className="create-coi-warnings">{validation.warnings?.map((warning) => <li key={warning}>{warning}</li>)}</ul>
                ) : null}
              </div>
            ) : null}
            <button type="button" onClick={() => void queryClient.invalidateQueries({ queryKey: ["coi"] })}>
              Refresh workspace
            </button>
          </section>

          <CreateCoiDeliveryPanel
            preview={preview}
            previewValidation={previewValidation}
            previewPending={previewMutation.isPending}
            job={job}
            generatePending={generateMutation.isPending}
            generateError={generateError}
            onGenerate={() => generateMutation.mutate()}
            onJobGmail={(gmail: CoiJobGmailData) => {
              setGeneratedJob((current) => {
                const base = current ?? job;
                return base ? { ...base, gmail } : current;
              });
              if (jobUuid) {
                queryClient.setQueryData(
                  ["coi", "job", jobUuid, batchUuid],
                  (previous: { data: CoiJobData } | undefined) =>
                    previous ? { data: { ...previous.data, gmail } } : previous,
                );
              }
            }}
            onBatchUuid={(nextBatch) => {
              setSearchParams((current) => {
                const next = new URLSearchParams(current);
                if (nextBatch) next.set("batch", nextBatch);
                else next.delete("batch");
                return next;
              }, { replace: true });
            }}
          />
        </>
      ) : null}
    </div>
  );
}
