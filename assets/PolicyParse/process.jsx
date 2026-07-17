// process.jsx — Upload zone + queue + inline PDF preview + extraction review

function ProcessPage() {
  const [activeId, setActiveId] = React.useState("q1");
  const [dragOver, setDragOver] = React.useState(false);
  const [editing, setEditing] = React.useState(null);

  const active = QUEUE.find(q => q.id === activeId);

  return (
    <>
      <PageHeader
        crumbs={["Workspace", "Process Policies"]}
        title="Process Policies"
        actions={<>
          <button className="btn"><IconHistory size={14}/> Recent batches</button>
          <button className="btn primary"><IconUpload size={14}/> Upload PDFs</button>
        </>}
      />

      <div
        className={`dropzone ${dragOver ? "dragover" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => { e.preventDefault(); setDragOver(false); }}
      >
        <div className="dz-icon"><IconUpload size={22}/></div>
        <h4>Drop policy PDFs here</h4>
        <p>Or <a style={{color:"var(--brand)", textDecoration:"underline"}}>browse files</a> · Gemini extraction · multi-document batches OK · 25 MB / file</p>
        <p style={{fontSize:11.5, color:"var(--ink-4)"}}>Daily budget: <b style={{color:"var(--ink-2)", fontFamily:"var(--font-mono)"}}>$3.20 / $8.40</b> · 38% used</p>
      </div>

      <div className="process-layout">
        <div className="card">
          <div className="card-h">
            <h3>Queue</h3>
            <div className="h-spacer"/>
            <span className="h-meta">{QUEUE.length} files</span>
          </div>
          <div className="queue-list">
            {QUEUE.map(q => <QueueItem key={q.id} q={q} active={q.id === activeId} onClick={() => setActiveId(q.id)} />)}
          </div>
        </div>

        <div>
          {active && (active.status === "review" || active.status === "done") ? (
            <ReviewPanel q={active} editing={editing} setEditing={setEditing}/>
          ) : (
            <ExtractingPanel q={active} />
          )}
        </div>
      </div>
    </>
  );
}

function QueueItem({ q, active, onClick }) {
  const statusBadge = () => {
    if (q.status === "review")     return <span className="badge warn"><span className="dot"/>Needs review</span>;
    if (q.status === "extracting") return <span className="badge info"><span className="dot"/>Extracting…</span>;
    if (q.status === "queued")     return <span className="badge neutral">Queued</span>;
    if (q.status === "done")       return <span className="badge ok"><span className="dot"/>Confirmed</span>;
    return null;
  };
  return (
    <button className={`queue-item ${active ? "active" : ""}`} onClick={onClick}>
      <div className="qi-icon"><IconFile size={14}/></div>
      <div style={{minWidth:0}}>
        <div className="qi-name" style={{overflow:"hidden", textOverflow:"ellipsis", whiteSpace:"nowrap"}}>{q.file}</div>
        <div className="qi-meta">
          {q.pages ? `${q.pages} pages · ` : ""}{q.conf ? `${q.conf}% conf` : q.status === "extracting" ? `${q.progress}%` : "—"}
        </div>
      </div>
      <div>{statusBadge()}</div>
    </button>
  );
}

function ExtractingPanel({ q }) {
  return (
    <div className="card" style={{minHeight: 580, display:"flex", flexDirection:"column"}}>
      <div className="card-h">
        <h3 style={{display:"flex", alignItems:"center", gap:8}}>
          <IconFile size={14}/>{q.file}
        </h3>
        <div className="h-spacer"/>
        <span className="badge info"><span className="dot"/>{q.status === "extracting" ? `Extracting · ${q.progress}%` : "Queued"}</span>
      </div>
      <div style={{flex:1, display:"grid", placeItems:"center", padding:32}}>
        <div style={{textAlign:"center", maxWidth: 360}}>
          <div style={{
            width:56, height:56, margin:"0 auto 16px",
            borderRadius: "var(--r-lg)",
            background: "var(--brand-soft)",
            color: "var(--brand)",
            display:"grid", placeItems:"center"
          }}>
            <IconSparkles size={26}/>
          </div>
          <div style={{fontSize: 15, fontWeight: 600, marginBottom: 4}}>
            {q.status === "extracting" ? "Gemini is reading this document" : "Waiting in queue"}
          </div>
          <div style={{fontSize: 12.5, color: "var(--ink-3)", marginBottom: 16}}>
            {q.status === "extracting"
              ? "Parsing pages, detecting carrier forms, and extracting structured fields."
              : `${q.file} will start once the current document completes.`}
          </div>
          {q.status === "extracting" && (
            <div style={{height: 6, background: "var(--surface-2)", borderRadius: 999, overflow: "hidden"}}>
              <div style={{height: "100%", width: `${q.progress}%`, background: "var(--brand)", borderRadius: 999, transition: "width 400ms"}}/>
            </div>
          )}
          {q.status === "extracting" && (
            <div style={{marginTop:10, fontSize: 11.5, color: "var(--ink-3)", fontFamily: "var(--font-mono)"}}>
              page 11 / 18 · ~12 s remaining
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function ReviewPanel({ q, editing, setEditing }) {
  return (
    <div>
      <div style={{display:"flex", alignItems:"center", justifyContent:"space-between", marginBottom:10}}>
        <div style={{display:"flex", alignItems:"center", gap:10}}>
          <IconFile size={16} style={{color:"var(--ink-3)"}}/>
          <div>
            <div style={{fontWeight:600, fontSize: 13.5}}>{q.file}</div>
            <div style={{fontSize: 11.5, color: "var(--ink-3)"}}>
              {q.pages} pages · extracted in 11.4s · <b style={{color: q.conf >= 95 ? "var(--ok)" : "oklch(0.5 0.13 70)"}}>{q.conf}% avg confidence</b> · 2 fields flagged
            </div>
          </div>
        </div>
        <div style={{display:"flex", gap:8}}>
          <button className="btn"><IconRefresh size={14}/> Re-extract</button>
          <button className="btn"><IconExport size={14}/> Discard</button>
          <button className="btn primary"><IconCheck size={14}/> Confirm & save</button>
        </div>
      </div>

      <div className="preview-grid">
        <div className="panel">
          <div className="panel-h">
            <b>Source PDF</b>
            <span style={{color:"var(--ink-3)"}}>Page 3 / {q.pages}</span>
            <div className="h-spacer"/>
            <button className="btn ghost sm"><IconChevL size={12}/></button>
            <button className="btn ghost sm"><IconChevR size={12}/></button>
            <button className="btn ghost sm"><IconDownload size={12}/></button>
          </div>
          <div className="pdf-stage">
            <div className="pdf-page">
              <div className="pdf-band"/>
              <h5>Commercial Auto Policy Declarations</h5>
              <div className="pdf-h-sub">Progressive Commercial · Policy 06823-9921-04 · Effective 06/01/2026</div>

              <div className="pdf-block">
                <h6>Named Insured</h6>
                <div className="pdf-kv"><b>Insured:</b> <mark className="hl brand">Hartline Logistics LLC</mark> dba Hartline Freight</div>
                <div className="pdf-kv"><b>DOT / MC:</b> <mark className="hl brand">2884512</mark> / <mark className="hl brand">MC-995412</mark></div>
                <div className="pdf-kv"><b>FEIN:</b> <mark className="hl brand">87-2104883</mark></div>
              </div>

              <div className="pdf-block">
                <h6>Policy Period</h6>
                <div className="pdf-grid">
                  <div className="pdf-kv"><b>Effective</b><mark className="hl brand">06/01/2026</mark></div>
                  <div className="pdf-kv"><b>Expires</b><mark className="hl brand">06/01/2027</mark></div>
                  <div className="pdf-kv"><b>Total Premium</b><mark className="hl brand">$8,245.00</mark></div>
                  <div className="pdf-kv"><b>Form</b><mark className="hl">MCS-90 included</mark></div>
                </div>
              </div>

              <div className="pdf-block">
                <h6>Coverages and Limits</h6>
                <div className="pdf-kv"><b>Auto Liability</b><mark className="hl brand">$1,000,000 CSL</mark></div>
                <div className="pdf-kv"><b>Motor Truck Cargo</b><mark className="hl brand">$100,000</mark></div>
                <div className="pdf-kv"><b>Physical Damage</b><mark className="hl brand">ACV — $1,000 ded.</mark></div>
                <div className="pdf-kv"><b>Trailer Interchange</b><mark className="hl">$50,000 see endt.</mark></div>
                <div className="pdf-kv"><b>UM/UIM</b><mark className="hl">Rejected (signed form attached)</mark></div>
                <span className="stripe s2"/>
                <span className="stripe s3"/>
                <span className="stripe s2"/>
              </div>

              <div className="pdf-block">
                <h6>Scheduled Vehicles</h6>
                <div className="pdf-kv"><b>Unit 1</b>2022 Freightliner Cascadia · VIN <mark className="hl brand">3AKJHHDR4NSNT2310</mark></div>
                <div className="pdf-kv"><b>Unit 2</b>2021 Peterbilt 579 · VIN <mark className="hl brand">1XPBDP9XALD712304</mark></div>
                <div className="pdf-kv"><b>Unit 3</b>2023 Kenworth T680 · VIN <mark className="hl brand">1XKYDP9X3PJ523112</mark></div>
              </div>
            </div>
          </div>
        </div>

        <div className="panel">
          <div className="panel-h">
            <b>Extracted fields</b>
            <span style={{color:"var(--ink-3)"}}>2 flagged · 18 confirmed</span>
            <div className="h-spacer"/>
            <button className="btn ghost sm"><IconFilter size={12}/> Flagged only</button>
          </div>
          <div className="ext-list">
            <FieldGroup name="Policyholder" fields={EXTRACTED.policyholder} editing={editing} setEditing={setEditing}/>
            <FieldGroup name="Policy" fields={EXTRACTED.policy} editing={editing} setEditing={setEditing}/>
            <FieldGroup name="Coverage" fields={EXTRACTED.coverage} editing={editing} setEditing={setEditing}/>
            <FieldGroup name="Vehicles (3)" fields={EXTRACTED.vehicles} editing={editing} setEditing={setEditing}/>
          </div>
        </div>
      </div>
    </div>
  );
}

function FieldGroup({ name, fields, editing, setEditing }) {
  return (
    <div className="ext-group">
      <div className="ext-group-h">
        <span>{name}</span>
        <span className="line"/>
      </div>
      {fields.map((f, i) => {
        const id = name + "-" + i;
        const isEditing = editing === id;
        const confTone = f.conf >= 95 ? "var(--ok)" : f.conf >= 85 ? "oklch(0.5 0.13 70)" : "var(--danger)";
        return (
          <div className="ext-field" key={id} onClick={() => setEditing(isEditing ? null : id)}>
            <div className="ef-label">{f.k}</div>
            <div className={`ef-val ${f.flag ? "flag" : ""}`}>
              {isEditing ? (
                <input className="input mono" defaultValue={f.v} autoFocus style={{height:24, fontSize:11.5}} onClick={(e)=>e.stopPropagation()}/>
              ) : (
                <>
                  {f.flag ? <IconFlag size={11} style={{color:"oklch(0.5 0.13 70)", flexShrink:0}}/> : null}
                  <span style={{flex:1, minWidth:0, overflow:"hidden", textOverflow:"ellipsis"}}>{f.v}</span>
                </>
              )}
            </div>
            <div className="ef-conf" style={{color: confTone}}>{f.conf}%</div>
          </div>
        );
      })}
    </div>
  );
}

Object.assign(window, { ProcessPage });
