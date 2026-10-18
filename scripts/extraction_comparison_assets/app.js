(() => {
  "use strict";

  const state = {
    data: null,
    cases: [],
    filteredCases: [],
    selectedCase: null,
    pageIndex: 0,
    onlyDifferences: false,
    noteByCase: readStorage("coi-comparison-notes", {}),
    collapsedPaths: new Set(),
  };
  const OPERATIONAL_DIFF_KEYS = new Set(["_extraction_run_id", "_source_document_sha256"]);

  const $ = (selector) => document.querySelector(selector);
  const byId = (id) => document.getElementById(id);
  const text = (value) => value === null || value === undefined ? "—" : String(value);

  function readStorage(key, fallback) {
    try { return JSON.parse(localStorage.getItem(key) || "") || fallback; } catch { return fallback; }
  }

  function writeStorage(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private browsing can deny storage */ }
  }

  function showToast(message) {
    const toast = byId("toast");
    toast.textContent = message;
    toast.classList.add("is-visible");
    window.clearTimeout(showToast.timer);
    showToast.timer = window.setTimeout(() => toast.classList.remove("is-visible"), 2600);
  }

  function formatDuration(value) {
    if (typeof value !== "number" || !Number.isFinite(value)) return "—";
    if (value < 1000) return `${Math.round(value)} ms`;
    return `${(value / 1000).toFixed(value < 10000 ? 2 : 1)} s`;
  }

  function formatCost(value) {
    if (typeof value !== "number" || !Number.isFinite(value)) return "—";
    return `$${value.toFixed(value < 0.01 ? 4 : 3)} est.`;
  }

  function formatCount(value) {
    return typeof value === "number" && Number.isFinite(value) ? value.toLocaleString() : "—";
  }

  function normalizeResult(result) {
    if (!result || typeof result !== "object") return { status: "pending" };
    return { ...result, status: result.status || "pending" };
  }

  function resultStatus(result) {
    const status = normalizeResult(result).status;
    if (status === "success" || status === "completed" || status === "pass") return "success";
    if (status === "error" || status === "failed" || status === "failure") return "error";
    if (status === "review" || status === "needs_review") return "review";
    return "pending";
  }

  function getModels() {
    const models = state.data?.models;
    if (Array.isArray(models) && models.length) return models.slice(0, 2);
    return [
      { id: "gemini", label: "Gemini", provider: "Gemini" },
      { id: "luna", label: "Luna", provider: "OpenAI" },
    ];
  }

  function modelLabel(model) {
    return model?.label || model?.name || model?.id || "Model";
  }

  function modelById(id) {
    return getModels().find((model) => model.id === id) || { id, label: id };
  }

  function resultFor(item, model, index) {
    const results = item?.results || {};
    if (results[model.id]) return normalizeResult(results[model.id]);
    const fallbackKeys = model.id === "gemini" ? ["gemini", "google", "baseline"] : ["luna", "openai", "candidate"];
    for (const key of fallbackKeys) if (results[key]) return normalizeResult(results[key]);
    const first = Object.values(results);
    return normalizeResult(first[index]);
  }

  function computeCaseStatus(item) {
    const statuses = getModels().map((model, index) => resultStatus(resultFor(item, model, index)));
    if (statuses.includes("error")) return "error";
    if (statuses.includes("review")) return "review";
    if (statuses.every((status) => status === "success")) return "complete";
    return "pending";
  }

  function populateFilters() {
    const select = byId("typeFilter");
    const types = [...new Set(state.cases.map((item) => item.document_type || item.pdf_kind).filter(Boolean))].sort();
    for (const type of types) { const option = document.createElement("option"); option.value = type; option.textContent = type; select.appendChild(option); }
  }

  function renderSummary() {
    const summary = state.data?.summary?.models || {};
    const models = getModels();
    const modelDetail = (model) => {
      const modelSummary = summary[model.id] || {};
      const failures = Number.isFinite(modelSummary.provider_call_failures)
        ? modelSummary.provider_call_failures
        : state.cases.reduce((total, item, index) => total + providerCallFailures(resultFor(item, model, index)), 0);
      const details = [];
      if (modelSummary.median_latency_ms) details.push(`median ${formatDuration(modelSummary.median_latency_ms)}`);
      if (typeof modelSummary.total_cost_usd === "number") details.push(`${formatCost(modelSummary.total_cost_usd)} total`);
      details.push(`${formatCount(failures)} provider call failure${failures === 1 ? "" : "s"}`);
      return details.join(" · ");
    };
    const stats = [
      { label: "Documents", value: state.cases.length, detail: `${state.cases.length ? "selected corpus" : "no cases loaded"}` },
      { label: `${modelLabel(models[0])} completed`, value: summary[models[0].id]?.completed ?? countResults(models[0]), detail: modelDetail(models[0]) },
      { label: `${modelLabel(models[1])} completed`, value: summary[models[1].id]?.completed ?? countResults(models[1]), detail: modelDetail(models[1]) },
      { label: "Estimated cost", value: totalCost(summary, models), detail: "token-based when available" },
    ];
    const container = byId("summaryStats");
    container.replaceChildren();
    for (const stat of stats) {
      const wrapper = document.createElement("div"); wrapper.className = "summary-stat";
      const label = document.createElement("span"); label.className = "label"; label.textContent = stat.label;
      const value = document.createElement("span"); value.className = "value"; value.textContent = typeof stat.value === "number" ? formatCount(stat.value) : stat.value;
      const detail = document.createElement("span"); detail.className = "detail"; detail.textContent = stat.detail;
      wrapper.append(label, value, detail); container.appendChild(wrapper);
    }
  }

  function countResults(model) { return state.cases.filter((item, index) => resultStatus(resultFor(item, model, index)) === "success").length; }

  function providerCallFailures(result) {
    const calls = result?.calls;
    if (Array.isArray(calls)) return calls.filter((call) => !call || call.status !== "success" || call.failed === true).length;
    return Number.isFinite(result?.provider_call_failures) ? Math.max(0, result.provider_call_failures) : 0;
  }

  function totalCost(summary, models) {
    const values = models.map((model) => summary[model.id]?.total_cost_usd).filter((value) => typeof value === "number");
    if (values.length) return `$${values.reduce((sum, value) => sum + value, 0).toFixed(3)}`;
    const caseValues = state.cases.flatMap((item) => models.map((model, index) => resultFor(item, model, index).cost_usd)).filter((value) => typeof value === "number");
    return caseValues.length ? `$${caseValues.reduce((sum, value) => sum + value, 0).toFixed(3)}` : "—";
  }

  function renderCaseList() {
    const search = byId("caseSearch").value.trim().toLowerCase();
    const type = byId("typeFilter").value;
    const status = byId("statusFilter").value;
    state.filteredCases = state.cases.filter((item) => {
      const searchable = [item.id, item.document_type, item.pdf_kind, item.product_type, item.pdf_url].filter(Boolean).join(" ").toLowerCase();
      const matchesSearch = !search || searchable.includes(search);
      const matchesType = type === "all" || (item.document_type || item.pdf_kind) === type;
      const matchesStatus = status === "all" || computeCaseStatus(item) === status;
      return matchesSearch && matchesType && matchesStatus;
    });
    const container = byId("caseList"); container.replaceChildren();
    byId("visibleCaseCount").textContent = String(state.filteredCases.length);
    for (const item of state.filteredCases) container.appendChild(caseRow(item));
    if (state.selectedCase && !state.filteredCases.some((item) => item.id === state.selectedCase.id)) {
      state.selectedCase = null; renderSelectedCase();
    }
  }

  function caseRow(item) {
    const button = document.createElement("button"); button.className = "case-row"; button.type = "button"; button.role = "option"; button.dataset.caseId = item.id; button.setAttribute("aria-selected", state.selectedCase?.id === item.id ? "true" : "false");
    const top = document.createElement("span"); top.className = "case-row-top";
    const id = document.createElement("span"); id.className = "case-id"; id.textContent = item.id || "Untitled case";
    const pages = document.createElement("span"); pages.className = "case-page-count"; pages.textContent = `${text(item.page_count)} pg`;
    top.append(id, pages);
    const meta = document.createElement("span"); meta.className = "case-row-meta";
    const kind = document.createElement("span"); kind.className = "type"; kind.textContent = item.document_type || item.pdf_kind || "Document";
    const dot = document.createElement("span"); dot.textContent = "·";
    const product = document.createElement("span"); product.className = "type"; product.textContent = item.product_type || "unspecified";
    meta.append(kind, dot, product);
    const pair = document.createElement("span"); pair.className = "case-status-pair";
    getModels().forEach((model, index) => { const statusDot = document.createElement("span"); statusDot.className = `status-dot status-dot-${resultStatus(resultFor(item, model, index))}`; statusDot.title = `${modelLabel(model)}: ${resultStatus(resultFor(item, model, index))}`; pair.appendChild(statusDot); });
    button.append(top, meta, pair); button.addEventListener("click", () => selectCase(item)); return button;
  }

  function selectCase(item) { state.selectedCase = item; state.pageIndex = 0; state.collapsedPaths = new Set(); renderCaseList(); renderSelectedCase(); }

  function renderSelectedCase() {
    const item = state.selectedCase;
    if (!item) { renderEmptyDocument(); renderEmptyEvidence(); return; }
    byId("documentTitle").textContent = item.id || "Untitled case";
    byId("documentMeta").textContent = [item.document_type || item.pdf_kind || "Document", item.product_type, item.page_count ? `${item.page_count} pages` : null].filter(Boolean).join(" · ");
    byId("documentKind").textContent = item.pdf_kind || item.document_type || "PDF";
    const hasPdf = Boolean(item.pdf_url && item.pdf_url !== "#");
    const open = byId("openPdf"); open.href = hasPdf ? item.pdf_url : "#"; open.setAttribute("aria-disabled", hasPdf ? "false" : "true");
    renderDocument(item); renderReference(item); renderEvidence(item); byId("reviewNotes").value = state.noteByCase[item.id] || "";
  }

  function renderEmptyDocument() { byId("documentTitle").textContent = "Select a case"; byId("documentMeta").textContent = "The selected PDF will appear here."; byId("openPdf").href = "#"; byId("documentToolbar").hidden = true; byId("documentStage").replaceChildren(emptyState("Choose a policy document", "Each page, extraction, and run metric will stay visible together for a grounded review.")); byId("referenceContext").hidden = true; byId("reviewNotes").value = ""; }

  function renderEmptyEvidence() { byId("modelGrid").replaceChildren(emptyState("Waiting for a case", "Select a document to inspect both model outputs.")); byId("differencesSection").hidden = true; }

  function emptyState(title, message) { const wrapper = document.createElement("div"); wrapper.className = "empty-state compact-empty"; const heading = document.createElement("h3"); heading.textContent = title; const copy = document.createElement("p"); copy.textContent = message; wrapper.append(heading, copy); return wrapper; }

  function renderDocument(item) {
    const stage = byId("documentStage"); stage.replaceChildren();
    const images = Array.isArray(item.page_images) ? item.page_images : [];
    const toolbar = byId("documentToolbar"); toolbar.hidden = !images.length && !item.pdf_url;
    if (images.length) {
      state.pageIndex = Math.min(state.pageIndex, images.length - 1);
      const image = document.createElement("img"); image.src = images[state.pageIndex]; image.alt = `${item.id || "Case"}, page ${state.pageIndex + 1}`; image.loading = "eager"; image.addEventListener("error", () => { image.replaceWith(emptyState("Page preview unavailable", "Use Open PDF to inspect the source document.")); }); stage.appendChild(image);
      byId("pageIndicator").textContent = `Page ${state.pageIndex + 1} of ${images.length}`; byId("previousPage").disabled = state.pageIndex === 0; byId("nextPage").disabled = state.pageIndex >= images.length - 1;
      byId("previousPage").onclick = () => { if (state.pageIndex > 0) { state.pageIndex -= 1; renderDocument(item); } };
      byId("nextPage").onclick = () => { if (state.pageIndex < images.length - 1) { state.pageIndex += 1; renderDocument(item); } };
      return;
    }
    if (item.pdf_url && item.pdf_url !== "#") { const frame = document.createElement("iframe"); frame.src = item.pdf_url; frame.title = `${item.id || "Case"} source PDF`; stage.appendChild(frame); byId("documentToolbar").hidden = false; byId("pageIndicator").textContent = item.page_count ? `${item.page_count} pages` : "PDF preview"; byId("previousPage").disabled = true; byId("nextPage").disabled = true; return; }
    stage.appendChild(emptyState("PDF unavailable", "The comparison record does not include a source URL."));
  }

  function renderReference(item) {
    const context = byId("referenceContext"); context.replaceChildren(); context.hidden = false;
    const left = document.createElement("span"); const strong = document.createElement("strong"); strong.textContent = "Reference context"; left.appendChild(strong); left.append(`  ${item.reference_status || item.groundtruth_status || "No reviewed answer attached"}`);
    const right = document.createElement("span"); if (Array.isArray(item.related_case_ids) && item.related_case_ids.length) right.textContent = `Related documents: ${item.related_case_ids.join(", ")}`; else right.textContent = "Use source evidence for personal review"; context.append(left, right);
  }

  function renderEvidence(item) {
    const grid = byId("modelGrid"); grid.replaceChildren(); const models = getModels();
    models.forEach((model, index) => grid.appendChild(modelCard(item, model, index)));
    renderDifferences(item);
  }

  function modelCard(item, model, index) {
    const result = resultFor(item, model, index); const status = resultStatus(result); const card = document.createElement("article"); card.className = "model-card";
    const header = document.createElement("div"); header.className = "model-card-header"; const title = document.createElement("div"); title.className = "model-card-title";
    const headingWrap = document.createElement("div"); const heading = document.createElement("h3"); heading.textContent = modelLabel(model); const provider = document.createElement("p"); provider.className = "provider-line"; provider.textContent = [model.provider, model.model].filter(Boolean).join(" · ") || "Configured extraction model"; headingWrap.append(heading, provider);
    const badge = document.createElement("span"); badge.className = `result-status result-status-${status}`; badge.textContent = status; title.append(headingWrap, badge); header.appendChild(title);
    const metrics = document.createElement("div"); metrics.className = "metric-row"; [
      ["Latency", formatDuration(result.latency_ms)], ["Cost", formatCost(result.cost_usd)], ["Tokens", formatCount(result.usage?.total_tokens)], ["Retries", formatCount(result.retries ?? 0)], ["Failed calls", formatCount(providerCallFailures(result))],
    ].forEach(([label, value]) => { const metric = document.createElement("div"); metric.className = "metric"; const l = document.createElement("span"); l.className = "metric-label"; l.textContent = label; const v = document.createElement("span"); v.className = "metric-value"; v.textContent = value; metric.append(l, v); metrics.appendChild(metric); }); header.appendChild(metrics); const review = document.createElement("p"); review.className = "provider-line"; review.textContent = result.system_review ? `System review: ${result.system_review.disposition}${result.system_review.reason_codes?.length ? " · " + result.system_review.reason_codes.join(", ") : ""}` : "System review: unavailable"; header.appendChild(review);
    const failedCalls = providerCallFailures(result); if (failedCalls > 0) { const warning = document.createElement("p"); warning.className = "provider-call-failure"; warning.textContent = `${formatCount(failedCalls)} provider call${failedCalls === 1 ? "" : "s"} failed. Pipeline status is reported separately.`; header.appendChild(warning); }
    card.appendChild(header);
    const shell = document.createElement("div"); shell.className = "output-shell"; const outputLabel = document.createElement("div"); outputLabel.className = "output-label"; const label = document.createElement("span"); label.textContent = "Full structured output"; const note = document.createElement("span"); note.className = "json-note"; note.textContent = result.output === undefined ? "no output" : "unfiltered"; outputLabel.append(label, note); shell.appendChild(outputLabel);
    if (status === "error") { const detail = document.createElement("div"); detail.className = "error-detail"; const error = result.error || {}; detail.textContent = [error.kind, error.code, error.message].filter(Boolean).join(" · ") || "The model did not produce an output."; shell.appendChild(detail); }
    else shell.appendChild(jsonTree(result.output === undefined ? null : result.output));
    card.appendChild(shell); return card;
  }

  function jsonTree(value, path = "root") {
    const tree = document.createElement("div"); tree.className = "json-tree";
    if (value === null || typeof value !== "object") { tree.appendChild(jsonValue(value)); return tree; }
    const entries = Array.isArray(value) ? value.map((entry, index) => [String(index), entry]) : Object.entries(value);
    if (!entries.length) { const empty = document.createElement("span"); empty.className = "json-empty"; empty.textContent = Array.isArray(value) ? "[]" : "{}"; tree.appendChild(empty); return tree; }
    entries.forEach(([key, child], index) => tree.appendChild(jsonNode(key, child, `${path}.${key}`, index === entries.length - 1))); return tree;
  }

  function jsonNode(key, value, path, isLast) {
    const fragment = document.createDocumentFragment(); const isObject = value !== null && typeof value === "object"; const row = document.createElement("div"); row.className = "json-row";
    const toggle = document.createElement("button"); toggle.className = "json-toggle"; toggle.type = "button"; toggle.textContent = isObject ? (state.collapsedPaths.has(path) ? "▸" : "▾") : ""; toggle.setAttribute("aria-label", isObject ? "Toggle nested value" : "Value");
    const name = document.createElement("span"); name.className = "json-key"; name.textContent = JSON.stringify(key); const punctuation = document.createElement("span"); punctuation.className = "json-punctuation"; punctuation.textContent = ":"; row.append(toggle, name, punctuation);
    if (!isObject) row.appendChild(jsonValue(value));
    fragment.appendChild(row);
    if (isObject && !state.collapsedPaths.has(path)) { const children = document.createElement("div"); children.className = "json-children"; const entries = Array.isArray(value) ? value.map((entry, index) => [String(index), entry]) : Object.entries(value); entries.forEach(([childKey, childValue], index) => children.appendChild(jsonNode(childKey, childValue, `${path}.${childKey}`, index === entries.length - 1))); fragment.appendChild(children); }
    if (isObject) toggle.addEventListener("click", () => { if (state.collapsedPaths.has(path)) state.collapsedPaths.delete(path); else state.collapsedPaths.add(path); renderSelectedCase(); });
    return fragment;
  }

  function jsonValue(value) { const element = document.createElement("span"); element.className = `json-value json-${value === null ? "null" : typeof value}`; element.textContent = JSON.stringify(value); return element; }

  function flatten(value, path = "root", result = {}) {
    if (value === null || typeof value !== "object") { result[path] = value; return result; }
    const entries = Array.isArray(value) ? value.map((entry, index) => [String(index), entry]) : Object.entries(value);
    if (!entries.length) result[path] = Array.isArray(value) ? "[]" : "{}";
    for (const [key, child] of entries) flatten(child, `${path}.${key}`, result); return result;
  }

  function renderDifferences(item) {
    const section = byId("differencesSection"); if (!state.onlyDifferences) { section.hidden = true; return; }
    const models = getModels(); const a = flatten(resultFor(item, models[0], 0).output ?? null); const b = flatten(resultFor(item, models[1], 1).output ?? null); const paths = [...new Set([...Object.keys(a), ...Object.keys(b)])].filter((path) => !isOperationalPath(path) && JSON.stringify(a[path]) !== JSON.stringify(b[path]));
    section.hidden = false; byId("differenceCount").textContent = String(paths.length); const body = byId("differenceBody"); body.replaceChildren();
    if (!paths.length) { const row = document.createElement("tr"); const cell = document.createElement("td"); cell.colSpan = 3; cell.textContent = "No field differences detected in the available outputs."; row.appendChild(cell); body.appendChild(row); return; }
    for (const path of paths) { const row = document.createElement("tr"); const pathCell = document.createElement("td"); pathCell.textContent = path; const aCell = document.createElement("td"); aCell.textContent = displayDiff(a[path]); const bCell = document.createElement("td"); bCell.textContent = displayDiff(b[path]); row.append(pathCell, aCell, bCell); body.appendChild(row); }
  }

  function displayDiff(value) { if (value === undefined) return "missing"; if (typeof value === "string") return value; try { return JSON.stringify(value); } catch { return String(value); } }

  function isOperationalPath(path) {
    const key = path.split(".").pop();
    return OPERATIONAL_DIFF_KEYS.has(key);
  }

  function exportReview() {
    const payload = { exported_at: new Date().toISOString(), selected_case_id: state.selectedCase?.id || null, notes: state.noteByCase, only_differences: state.onlyDifferences };
    const link = document.createElement("a"); link.href = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" })); link.download = "comparison-review.json"; link.click(); URL.revokeObjectURL(link.href); showToast("Review notes exported.");
  }

  function setEvents() {
    ["caseSearch", "typeFilter", "statusFilter"].forEach((id) => byId(id).addEventListener("input", renderCaseList));
    byId("diffToggle").addEventListener("change", (event) => { state.onlyDifferences = event.target.checked; if (state.selectedCase) renderDifferences(state.selectedCase); });
    byId("exportReview").addEventListener("click", exportReview);
    byId("reviewNotes").addEventListener("input", (event) => {
      if (!state.selectedCase?.id) return;
      state.noteByCase[state.selectedCase.id] = event.target.value;
      writeStorage("coi-comparison-notes", state.noteByCase);
      byId("notesSaved").textContent = "Saved locally";
    });
  }

  async function load() {
    setEvents();
    try {
      const response = await fetch("./comparison.json", { cache: "no-store" });
      if (!response.ok) throw new Error(`comparison.json returned ${response.status}`);
      const data = await response.json();
      state.data = data && typeof data === "object" ? data : {};
      state.cases = Array.isArray(state.data.cases) ? state.data.cases : [];
      populateFilters(); renderSummary(); renderCaseList();
      byId("datasetStatus").textContent = state.data.created_at ? `Run created ${new Date(state.data.created_at).toLocaleString()}` : "Local comparison data";
      const firstId = readStorage("coi-comparison-selected-case", null); const first = state.cases.find((item) => item.id === firstId) || state.cases[0]; if (first) selectCase(first);
    } catch (error) {
      byId("datasetStatus").textContent = "Comparison data unavailable";
      byId("caseList").replaceChildren(emptyState("Could not load comparison.json", "Start the local comparison server and make sure the run manifest is beside this viewer."));
      showToast(error.message || "Could not load comparison data.");
    }
  }

  window.addEventListener("beforeunload", () => { if (state.selectedCase?.id) writeStorage("coi-comparison-selected-case", state.selectedCase.id); });
  load();
})();
