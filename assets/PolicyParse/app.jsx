// app.jsx — root, routes, tweaks panel wiring

const TWEAK_DEFAULTS = /*EDITMODE-BEGIN*/{
  "sidebarStyle": "labeled",
  "density": "comfortable",
  "dashLayout": "strip"
}/*EDITMODE-END*/;

function App() {
  const [t, setTweak] = useTweaks(TWEAK_DEFAULTS);
  const [page, setPage] = React.useState("dashboard");

  const sidebarStyle = t.sidebarStyle; // "rail" | "labeled" | "topnav" | "hidden"
  const density = t.density;            // "comfortable" | "compact"
  const dashLayout = t.dashLayout;      // "strip" | "spatial" | "timeline"

  const navMode = sidebarStyle === "topnav" ? "top" : sidebarStyle === "hidden" ? "hidden" : "side";

  return (
    <div className="app" data-density={density} data-nav={navMode}>
      {navMode === "side" && <Sidebar page={page} setPage={setPage} sidebarStyle={sidebarStyle} />}
      {navMode === "top" && <TopNav page={page} setPage={setPage}/>}

      <div className="main">
        {navMode !== "top" && <Topbar/>}
        <div className="content">
          <div className="content-inner" data-screen-label={
            page === "dashboard" ? "01 Dashboard" :
            page === "process"   ? "02 Process Policies" :
            page === "database"  ? "03 Database" :
            page === "coi"       ? "04 Create COI" :
            page === "reports"   ? "05 Reports" :
            page === "audit"     ? "06 Audit Log" :
            page === "settings"  ? "07 Settings" : page
          }>
            {page === "dashboard" && <Dashboard layout={dashLayout} setPage={setPage}/>}
            {page === "process"   && <ProcessPage/>}
            {page === "database"  && <DatabasePage/>}
            {page === "coi"       && <CoiPage/>}
            {(page === "reports" || page === "audit" || page === "settings") && <ComingSoon name={page}/>}
          </div>
        </div>
      </div>

      <TweaksPanel>
        <TweakSection label="Layout"/>
        <TweakRadio
          label="Sidebar"
          value={sidebarStyle}
          options={["rail", "labeled", "topnav", "hidden"]}
          onChange={v => setTweak("sidebarStyle", v)}
        />
        <TweakRadio
          label="Density"
          value={density}
          options={["comfortable", "compact"]}
          onChange={v => setTweak("density", v)}
        />
        <TweakSection label="Dashboard"/>
        <TweakRadio
          label="Layout"
          value={dashLayout}
          options={["strip", "spatial", "timeline"]}
          onChange={v => setTweak("dashLayout", v)}
        />
        <TweakSection label="Navigate"/>
        <div style={{display:"grid", gridTemplateColumns:"1fr 1fr", gap: 6}}>
          {[
            ["dashboard","Dashboard"],
            ["process","Process"],
            ["database","Database"],
            ["coi","Create COI"],
          ].map(([id, label]) =>
            <button key={id} className="twk-pill" onClick={()=>setPage(id)}
              style={{
                padding: "5px 8px", fontSize: 11.5,
                borderRadius: 5, border: "1px solid rgba(41,38,27,0.18)",
                background: page === id ? "rgba(41,38,27,0.85)" : "rgba(255,255,255,0.5)",
                color: page === id ? "white" : "inherit"
              }}>
              {label}
            </button>
          )}
        </div>
      </TweaksPanel>
    </div>
  );
}

function ComingSoon({ name }) {
  return (
    <>
      <PageHeader crumbs={["Workspace"]} title={name.charAt(0).toUpperCase()+name.slice(1)}/>
      <div className="card">
        <div className="card-body" style={{padding: 60, textAlign:"center"}}>
          <div style={{
            width: 60, height: 60, margin:"0 auto 16px",
            borderRadius: "var(--r-lg)", background: "var(--surface-2)",
            display: "grid", placeItems: "center", color: "var(--ink-3)"
          }}><IconZap size={28}/></div>
          <h2 style={{margin: 0, fontSize: 17, fontWeight: 600}}>{name.charAt(0).toUpperCase()+name.slice(1)} — placeholder</h2>
          <p style={{color: "var(--ink-3)", fontSize: 13, margin: "6px 0 0", maxWidth: 380, marginInline: "auto"}}>
            This route exists in nav, but design lives in the four core screens for now: Dashboard, Process, Database, Create COI.
          </p>
        </div>
      </div>
    </>
  );
}

const root = ReactDOM.createRoot(document.getElementById("root"));
root.render(<App/>);
