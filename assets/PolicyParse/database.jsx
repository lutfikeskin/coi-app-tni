// database.jsx — searchable policy table with filters + bulk actions

function DatabasePage() {
  const [selected, setSelected] = React.useState(new Set());
  const [filterStatus, setFilterStatus] = React.useState("all"); // all/expiring/lapsed/active
  const [filterCarrier, setFilterCarrier] = React.useState("all");
  const [filterType, setFilterType] = React.useState("all");
  const [query, setQuery] = React.useState("");

  const filtered = POLICIES.filter(p => {
    if (filterStatus === "expiring" && !(p.expIn >= 0 && p.expIn <= 30)) return false;
    if (filterStatus === "lapsed"   && p.status !== "lapsed") return false;
    if (filterStatus === "active"   && p.status !== "active") return false;
    if (filterCarrier !== "all" && p.carrier !== +filterCarrier) return false;
    if (filterType !== "all" && p.type !== filterType) return false;
    if (query) {
      const q = query.toLowerCase();
      const insured = INSUREDS[p.insured].toLowerCase();
      if (!p.id.toLowerCase().includes(q) && !insured.includes(q)) return false;
    }
    return true;
  });

  const allSelected = filtered.length > 0 && filtered.every(p => selected.has(p.id));
  const someSelected = filtered.some(p => selected.has(p.id));

  const toggle = (id) => {
    const n = new Set(selected);
    if (n.has(id)) n.delete(id); else n.add(id);
    setSelected(n);
  };
  const toggleAll = () => {
    if (allSelected) setSelected(new Set());
    else setSelected(new Set(filtered.map(p => p.id)));
  };

  return (
    <>
      <PageHeader
        crumbs={["Workspace", "Database"]}
        title="Policy Database"
        actions={<>
          <button className="btn"><IconExport size={14}/> Export</button>
          <button className="btn"><IconColumns size={14}/> Columns</button>
          <button className="btn primary"><IconPlus size={14}/> New policy</button>
        </>}
      />

      <div className="card" style={{overflow:"hidden"}}>
        <div className="filterbar">
          <div className="searchbar" style={{minWidth: 280, height: 30}}>
            <IconSearch size={13}/>
            <input
              className="input"
              style={{border:"none", background:"transparent", boxShadow:"none", height: 28, padding: 0, fontSize: 12.5}}
              placeholder="Search ID, insured, VIN…"
              value={query}
              onChange={e => setQuery(e.target.value)}
            />
          </div>

          <span className="chip-label">Status</span>
          <Chip active={filterStatus === "all"} onClick={() => setFilterStatus("all")}>All</Chip>
          <Chip active={filterStatus === "active"} onClick={() => setFilterStatus("active")}>Active</Chip>
          <Chip active={filterStatus === "expiring"} onClick={() => setFilterStatus("expiring")}>Expiring ≤30 d</Chip>
          <Chip active={filterStatus === "lapsed"} onClick={() => setFilterStatus("lapsed")}>Lapsed</Chip>

          <div style={{width:1, height: 18, background:"var(--border)"}}/>

          <span className="chip-label">Carrier</span>
          <select className="input" style={{width: 180, height: 28, fontSize: 12.5}} value={filterCarrier} onChange={e=>setFilterCarrier(e.target.value)}>
            <option value="all">All carriers</option>
            {CARRIERS.map((c,i)=><option key={c.id} value={i}>{c.name}</option>)}
          </select>

          <span className="chip-label">Type</span>
          <select className="input" style={{width: 160, height: 28, fontSize: 12.5}} value={filterType} onChange={e=>setFilterType(e.target.value)}>
            <option value="all">All types</option>
            {POLICY_TYPES.map(t=><option key={t.key} value={t.key}>{t.label}</option>)}
          </select>

          <div style={{flex:1}}/>
          <span style={{fontSize:11.5, color:"var(--ink-3)"}}>
            {filtered.length} of {POLICIES.length} policies
          </span>
        </div>

        {selected.size > 0 && (
          <div className="bulkbar">
            <span><b>{selected.size}</b> selected</span>
            <div className="b-sep"/>
            <button className="b-btn"><IconCertificate size={12}/> Issue COI</button>
            <button className="b-btn"><IconExport size={12}/> Export CSV</button>
            <button className="b-btn"><IconFlag size={12}/> Tag</button>
            <button className="b-btn"><IconRefresh size={12}/> Re-extract</button>
            <div style={{flex:1}}/>
            <button className="b-btn" style={{background:"rgba(255,80,80,0.18)"}}><IconTrash size={12}/> Archive</button>
            <button className="b-btn" onClick={()=>setSelected(new Set())}><IconClose size={12}/> Clear</button>
          </div>
        )}

        <div style={{overflowX:"auto"}}>
          <table className="tbl">
            <thead>
              <tr>
                <th className="check">
                  <span
                    className={`chk ${allSelected ? "checked" : someSelected ? "indeterminate" : ""}`}
                    onClick={toggleAll}
                  >
                    {allSelected ? <IconCheck size={11}/> : someSelected ? <span style={{display:"block", width:7, height:2, background:"white"}}/> : null}
                  </span>
                </th>
                <th>Policy ID</th>
                <th>Insured</th>
                <th>Carrier</th>
                <th>Type</th>
                <th style={{textAlign:"right"}}>Vehicles</th>
                <th style={{textAlign:"right"}}>Premium</th>
                <th>Expires</th>
                <th>Status</th>
                <th style={{width:80}}></th>
              </tr>
            </thead>
            <tbody>
              {filtered.length === 0 && (
                <tr>
                  <td colSpan={10} className="empty">No policies match these filters.</td>
                </tr>
              )}
              {filtered.map(p => {
                const isSel = selected.has(p.id);
                const expDate = makeDate(p.expIn);
                const statusBadge =
                  p.status === "lapsed"   ? <span className="badge danger"><span className="dot"/>Lapsed</span> :
                  p.expIn <= 30           ? <span className="badge warn"><span className="dot"/>Expiring</span> :
                  <span className="badge ok"><span className="dot"/>Active</span>;

                return (
                  <tr key={p.id} className={isSel ? "selected" : ""}>
                    <td className="check">
                      <span className={`chk ${isSel ? "checked" : ""}`} onClick={() => toggle(p.id)}>
                        {isSel ? <IconCheck size={11}/> : null}
                      </span>
                    </td>
                    <td className="num"><b style={{fontWeight: 600}}>{p.id}</b></td>
                    <td>{INSUREDS[p.insured]}</td>
                    <td className="muted">{CARRIERS[p.carrier].name}</td>
                    <td>
                      <span className="badge brand">{POLICY_TYPES.find(t=>t.key===p.type).label}</span>
                    </td>
                    <td className="num" style={{textAlign:"right"}}>{p.vehicles}</td>
                    <td className="num" style={{textAlign:"right"}}>${p.premium.toLocaleString("en-US",{minimumFractionDigits:2})}</td>
                    <td className="num muted">{fmtShort(expDate)} <span style={{color: p.expIn <=30 && p.expIn>=0 ? "var(--warn)" : p.expIn<0 ? "var(--danger)" : "var(--ink-4)"}}>· {p.expIn >= 0 ? `${p.expIn} d` : `−${-p.expIn} d`}</span></td>
                    <td>{statusBadge}</td>
                    <td>
                      <div className="row-actions">
                        <button className="iconbtn" title="View" style={{width:24, height:24}}><IconEye size={13}/></button>
                        <button className="iconbtn" title="Create COI" style={{width:24, height:24}}><IconCertificate size={13}/></button>
                        <button className="iconbtn" title="More" style={{width:24, height:24}}><IconMore size={13}/></button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <div style={{
          display:"flex", alignItems:"center", justifyContent:"space-between",
          padding:"10px 14px", borderTop:"1px solid var(--border)",
          fontSize: 12, color:"var(--ink-3)"
        }}>
          <span>Showing 1 – {filtered.length} of {filtered.length}</span>
          <div style={{display:"flex", gap:6, alignItems:"center"}}>
            <button className="btn ghost sm" disabled><IconChevL size={12}/></button>
            <span style={{fontFamily:"var(--font-mono)"}}>1 / 1</span>
            <button className="btn ghost sm" disabled><IconChevR size={12}/></button>
          </div>
        </div>
      </div>
    </>
  );
}

function Chip({ active, onClick, children }) {
  return (
    <button className={`chip ${active ? "active" : ""}`} onClick={onClick}>{children}</button>
  );
}

Object.assign(window, { DatabasePage, Chip });
