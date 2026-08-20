(() => {
  const state = {
    jobId: null,
    sourceFilename: "",
    pdfObjectUrl: null,
    raw: null,
    policyTypes: [],
  };

  const $ = (id) => document.getElementById(id);

  const OVERVIEW_FIELDS = [
    ["carrier_name", "Carrier"],
    ["underwriter_name", "Underwriter"],
    ["policy_number", "Policy #"],
    ["naic_number", "NAIC"],
    ["premium", "Premium"],
    ["effective_date", "Effective"],
    ["expiration_date", "Expiration"],
    ["insured_name", "Insured"],
    ["business_name", "Business name"],
    ["insured_address", "Address"],
    ["insured_city", "City"],
    ["insured_state_code", "State"],
    ["insured_zip", "Zip"],
    ["status", "Status"],
  ];

  const LIMIT_FIELDS = [
    ["liability_limit", "Auto liability"],
    ["cargo_limit", "Cargo limit"],
    ["cargo_deductible", "Cargo deductible"],
    ["reefer_breakdown_limit", "Reefer breakdown limit"],
    ["reefer_breakdown_deductible", "Reefer breakdown deductible"],
    ["general_liability_limit", "GL occurrence"],
    ["general_aggregate_limit", "GL aggregate"],
    ["products_completed_ops_aggregate", "Products/completed ops"],
    ["um_uim_limit", "UM/UIM"],
    ["med_pay_limit", "Med pay"],
    ["pip_limit", "PIP"],
    ["comp_deductible", "Comp deductible"],
    ["coll_deductible", "Coll deductible"],
  ];

  const VEHICLE_COLS = [
    ["year", "Year"],
    ["make", "Make"],
    ["model", "Model"],
    ["vin", "VIN"],
    ["type", "Type"],
    ["gvw", "GVW"],
    ["comp_deductible", "Comp ded"],
    ["coll_deductible", "Coll ded"],
  ];

  const DRIVER_COLS = [
    ["full_name", "Name"],
    ["license_number", "License #"],
    ["is_excluded", "Excluded"],
  ];

  const COVERAGE_COLS = [
    ["type", "Type"],
    ["coverage_code", "Code"],
    ["vehicle_vin", "VIN"],
    ["per_occurrence", "Per occ"],
    ["aggregate", "Aggregate"],
    ["combined_single_limit", "CSL"],
    ["deductible", "Deductible"],
  ];

  const INTEREST_COLS = [
    ["name", "Name"],
    ["address", "Address"],
    ["interest_type", "Interest type"],
  ];

  function setStatus(el, message, kind) {
    el.textContent = message || "";
    el.classList.remove("error", "ok");
    if (kind) el.classList.add(kind);
  }

  function displayVal(v) {
    if (v === null || v === undefined) return "";
    return String(v);
  }

  function policyOf(raw) {
    return raw && typeof raw.policy === "object" && raw.policy ? raw.policy : {};
  }

  function ensureArrays(raw) {
    if (!Array.isArray(raw.vehicles)) raw.vehicles = [];
    if (!Array.isArray(raw.drivers)) raw.drivers = [];
    if (!Array.isArray(raw.coverages)) raw.coverages = [];
    if (!Array.isArray(raw.additional_interests)) raw.additional_interests = [];
  }

  function buildFieldGrid(container, fields, values) {
    container.innerHTML = "";
    const grid = document.createElement("div");
    grid.className = "field-grid";
    for (const [key, label] of fields) {
      const lab = document.createElement("label");
      if (key === "insured_address") lab.classList.add("full");
      lab.textContent = label;
      const input = document.createElement("input");
      input.type = "text";
      input.dataset.field = key;
      input.value = displayVal(values[key]);
      lab.appendChild(input);
      grid.appendChild(lab);
    }
    container.appendChild(grid);
  }

  function readFieldGrid(container) {
    const out = {};
    container.querySelectorAll("input[data-field]").forEach((input) => {
      const key = input.dataset.field;
      const val = input.value.trim();
      out[key] = val === "" ? null : val;
    });
    return out;
  }

  function coverageEditorRows(coverages) {
    return (coverages || []).map((c) => {
      const limits = c && typeof c.limits === "object" && c.limits ? c.limits : {};
      return {
        type: c.display_name || c.type || "",
        coverage_code: c.coverage_code || "",
        vehicle_vin: c.vehicle_vin || "",
        per_occurrence: limits.per_occurrence ?? "",
        aggregate: limits.aggregate ?? "",
        combined_single_limit: limits.combined_single_limit ?? "",
        deductible: c.deductible ?? "",
        _original: c,
      };
    });
  }

  function coveragesFromEditorRows(rows) {
    return rows.map((row) => {
      const base =
        row._original && typeof row._original === "object" ? { ...row._original } : {};
      const limits =
        base.limits && typeof base.limits === "object" ? { ...base.limits } : {};
      const num = (v) => {
        if (v === "" || v === null || v === undefined) return null;
        const n = Number(String(v).replace(/[,$]/g);
        return Number.isFinite(n) ? n : null;
      };
      if (row.type) {
        base.display_name = row.type;
        base.type = row.type;
      }
      if (row.coverage_code !== undefined) base.coverage_code = row.coverage_code || null;
      if (row.vehicle_vin !== undefined) base.vehicle_vin = row.vehicle_vin || null;
      limits.per_occurrence = num(row.per_occurrence);
      limits.aggregate = num(row.aggregate);
      limits.combined_single_limit = num(row.combined_single_limit);
      base.limits = limits;
      base.deductible = num(row.deductible);
      delete base._original;
      return base;
    });
  }

  function renderTable(container, cols, rows, { boolKeys = [] } = {}) {
    container.innerHTML = "";
    const wrap = document.createElement("div");
    wrap.className = "table-wrap";
    const table = document.createElement("table");
    table.className = "edit";
    const thead = document.createElement("thead");
    const hr = document.createElement("tr");
    for (const [, label] of cols) {
      const th = document.createElement("th");
      th.textContent = label;
      hr.appendChild(th);
    }
    const thAction = document.createElement("th");
    thAction.textContent = "";
    hr.appendChild(thAction);
    thead.appendChild(hr);
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    rows.forEach((row, idx) => {
      const tr = document.createElement("tr");
      tr.dataset.index = String(idx);
      for (const [key] of cols) {
        const td = document.createElement("td");
        if (boolKeys.includes(key)) {
          const sel = document.createElement("select");
          sel.dataset.key = key;
          ["false", "true"].forEach((v) => {
            const opt = document.createElement("option");
            opt.value = v;
            opt.textContent = v;
            sel.appendChild(opt);
          });
          sel.value = row[key] ? "true" : "false";
          td.appendChild(sel);
        } else {
          const input = document.createElement("input");
          input.type = "text";
          input.dataset.key = key;
          input.value = displayVal(row[key]);
          td.appendChild(input);
        }
        tr.appendChild(td);
      }
      const tdDel = document.createElement("td");
      const del = document.createElement("button");
      del.type = "button";
      del.textContent = "Remove";
      del.addEventListener("click", () => {
        rows.splice(idx, 1);
        renderTable(container, cols, rows, { boolKeys });
      });
      tdDel.appendChild(del);
      tr.appendChild(tdDel);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    container.appendChild(wrap);

    const actions = document.createElement("div");
    actions.className = "row-actions";
    const add = document.createElement("button");
    add.type = "button";
    add.textContent = "Add row";
    add.addEventListener("click", () => {
      const blank = {};
      for (const [key] of cols) blank[key] = boolKeys.includes(key) ? false : "";
      rows.push(blank);
      renderTable(container, cols, rows, { boolKeys });
    });
    actions.appendChild(add);
    container.appendChild(actions);

    container._rows = rows;
    container._cols = cols;
    container._boolKeys = boolKeys;
  }

  function readTable(container) {
    const cols = container._cols || [];
    const boolKeys = container._boolKeys || [];
    const rows = [];
    container.querySelectorAll("tbody tr").forEach((tr) => {
      const row = {};
      for (const [key] of cols) {
        if (boolKeys.includes(key)) {
          const sel = tr.querySelector(`select[data-key="${key}"]`);
          row[key] = sel ? sel.value === "true" : false;
        } else {
          const input = tr.querySelector(`input[data-key="${key}"]`);
          const val = input ? input.value.trim() : "";
          row[key] = val === "" ? null : val;
        }
      }
      const originalIndex = Number(tr.dataset.index);
      const prior = (container._rows || [])[originalIndex];
      if (prior && prior._original) row._original = prior._original;
      rows.push(row);
    });
    return rows;
  }

  function populateEditors(raw) {
    ensureArrays(raw);
    const policy = policyOf(raw);
    buildFieldGrid($("tab-overview"), OVERVIEW_FIELDS, policy);
    buildFieldGrid($("tab-limits"), LIMIT_FIELDS, policy);
    renderTable($("tab-vehicles"), VEHICLE_COLS, (raw.vehicles || []).map((v) => ({ ...v })));
    renderTable($("tab-drivers"), DRIVER_COLS, (raw.drivers || []).map((d) => ({ ...d })), {
      boolKeys: ["is_excluded"],
    });
    renderTable($("tab-coverages"), COVERAGE_COLS, coverageEditorRows(raw.coverages || []));
    renderTable(
      $("tab-interests"),
      INTEREST_COLS,
      (raw.additional_interests || []).map((a) => ({ ...a }))
    );
  }

  function buildCorrectedPayload() {
    if (!state.raw) return null;
    const corrected = JSON.parse(JSON.stringify(state.raw));
    ensureArrays(corrected);
    if (!corrected.policy || typeof corrected.policy !== "object") corrected.policy = {};
    Object.assign(corrected.policy, readFieldGrid($("tab-overview")));
    Object.assign(corrected.policy, readFieldGrid($("tab-limits")));

    corrected.vehicles = readTable($("tab-vehicles")).map((row) => {
      const out = { ...row };
      delete out._original;
      if (out.year !== null && out.year !== undefined && out.year !== "") {
        const y = Number(out.year);
        out.year = Number.isFinite(y) ? y : out.year;
      }
      if (out.gvw !== null && out.gvw !== undefined && out.gvw !== "") {
        const g = Number(out.gvw);
        out.gvw = Number.isFinite(g) ? g : out.gvw;
      }
      return out;
    });
    corrected.drivers = readTable($("tab-drivers")).map((row) => {
      const out = { ...row };
      delete out._original;
      return out;
    });
    corrected.coverages = coveragesFromEditorRows(readTable($("tab-coverages")));
    corrected.additional_interests = readTable($("tab-interests")).map((row) => {
      const out = { ...row };
      delete out._original;
      return out;
    });
    return corrected;
  }

  function showRawJson() {
    $("rawJson").textContent = state.raw
      ? JSON.stringify(state.raw, null, 2)
      : "";
  }

  function showCorrectedJson() {
    const corrected = buildCorrectedPayload();
    $("correctedJson").textContent = corrected
      ? JSON.stringify(corrected, null, 2)
      : "";
  }

  function applySuggestedMeta(meta) {
    if (!meta) return;
    if (!$("fixtureId").value) $("fixtureId").value = meta.fixture_id || "";
    if (!$("carrier").value) $("carrier").value = meta.carrier || "";
    if (!$("documentType").value) $("documentType").value = meta.document_type || "";
    if (meta.policy_type) {
      const select = $("policyType");
      if ([...select.options].some((o) => o.value === meta.policy_type)) {
        select.value = meta.policy_type;
      }
    }
  }

  async function loadMeta() {
    const res = await fetch("/api/meta");
    const data = await res.json();
    state.policyTypes = data.policy_types || [];
    const select = $("policyType");
    select.innerHTML = "";
    const blank = document.createElement("option");
    blank.value = "";
    blank.textContent = "(auto / from document)";
    select.appendChild(blank);
    for (const pt of state.policyTypes) {
      const opt = document.createElement("option");
      opt.value = pt;
      opt.textContent = pt;
      select.appendChild(opt);
    }
    if (data.default_correction_tag) {
      $("correctionTag").value = data.default_correction_tag;
    }
  }

  async function onExtract() {
    const fileInput = $("pdfFile");
    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      setStatus($("extractStatus"), "Choose a PDF first.", "error");
      return;
    }
    setStatus($("extractStatus"), "Extracting…");
    $("btnExtract").disabled = true;
    try {
      const form = new FormData();
      form.append("pdf", file, file.name);
      form.append("policy_type", $("policyType").value || "");
      form.append("force_refresh", $("forceRefresh").checked ? "true" : "false");
      const res = await fetch("/api/extract", { method: "POST", body: form });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.error || `Extract failed (${res.status})`);
      }
      if (data.error && !data.raw) {
        throw new Error(data.error);
      }
      state.jobId = data.job_id;
      state.sourceFilename = data.source_filename || file.name;
      state.raw = data.raw;
      if (state.pdfObjectUrl) URL.revokeObjectURL(state.pdfObjectUrl);
      state.pdfObjectUrl = URL.createObjectURL(file);
      $("pdfFrame").src = state.pdfObjectUrl;
      $("results").classList.remove("hidden");
      applySuggestedMeta(data.suggested_meta);
      if (!$("fixtureId").value && data.suggested_meta) {
        $("fixtureId").value = data.suggested_meta.fixture_id || "";
      }
      populateEditors(state.raw || {});
      showRawJson();
      showCorrectedJson();
      const warn = data.error ? ` (pipeline warning: ${data.error})` : "";
      setStatus($("extractStatus"), `Done.${warn}`, data.error ? "error" : "ok");
    } catch (err) {
      setStatus($("extractStatus"), err.message || String(err), "error");
    } finally {
      $("btnExtract").disabled = false;
    }
  }

  function saveBody(mode) {
    const corrected = buildCorrectedPayload();
    return {
      mode,
      job_id: state.jobId,
      fixture_id: $("fixtureId").value.trim(),
      carrier: $("carrier").value.trim() || "generic",
      document_type: $("documentType").value.trim() || "unknown",
      policy_type: $("policyType").value.trim() || (state.raw?.classification?.policy_type) || "unknown",
      source_filename: state.sourceFilename,
      layout_fingerprint:
        state.raw?.variant_fingerprint ||
        state.raw?.layout_fingerprint ||
        "",
      notes: $("notes").value,
      correction_tag: $("correctionTag").value.trim() || "human_corrected",
      raw: state.raw,
      corrected,
      include_corrected: false,
    };
  }

  async function onSavePack() {
    if (!state.raw) {
      setStatus($("saveStatus"), "Extract a PDF first.", "error");
      return;
    }
    if (!$("fixtureId").value.trim()) {
      setStatus($("saveStatus"), "Fixture ID is required.", "error");
      return;
    }
    setStatus($("saveStatus"), "Saving pack…");
    try {
      const res = await fetch("/api/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(saveBody("pack")),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || `Save failed (${res.status})`);
      $("savePaths").textContent = JSON.stringify(data.paths, null, 2);
      setStatus($("saveStatus"), "Saved PDF + raw.json", "ok");
    } catch (err) {
      setStatus($("saveStatus"), err.message || String(err), "error");
    }
  }

  async function onSaveCorrected() {
    if (!state.raw) {
      setStatus($("saveStatus"), "Extract a PDF first.", "error");
      return;
    }
    if (!$("fixtureId").value.trim()) {
      setStatus($("saveStatus"), "Fixture ID is required.", "error");
      return;
    }
    showCorrectedJson();
    setStatus($("saveStatus"), "Saving corrected.json…");
    try {
      const res = await fetch("/api/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(saveBody("corrected")),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || `Save failed (${res.status})`);
      $("savePaths").textContent = JSON.stringify(data.paths, null, 2);
      setStatus($("saveStatus"), "Saved corrected.json", "ok");
    } catch (err) {
      setStatus($("saveStatus"), err.message || String(err), "error");
    }
  }

  function wireTabs() {
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
        document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        const panel = document.getElementById(`tab-${btn.dataset.tab}`);
        if (panel) panel.classList.add("active");
      });
    });
  }

  async function boot() {
    wireTabs();
    $("btnExtract").addEventListener("click", onExtract);
    $("btnSavePack").addEventListener("click", onSavePack);
    $("btnSaveCorrected").addEventListener("click", onSaveCorrected);
    $("btnRefreshCorrectedPreview").addEventListener("click", () => {
      showCorrectedJson();
      setStatus($("saveStatus"), "Corrected preview refreshed.", "ok");
    });
    await loadMeta();
  }

  boot().catch((err) => {
    setStatus($("extractStatus"), err.message || String(err), "error");
  });
})();
