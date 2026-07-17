// chrome.jsx — sidebar, top nav, topbar, page header
// Relies on global icons.

function Sidebar({ page, setPage, sidebarStyle }) {
  if (sidebarStyle === "hidden") return null;
  return (
    <aside className="sidebar" data-style={sidebarStyle}>
      <div className="brand-mark">
        <div className="pp-logo">
          <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true">
            <path d="M3 2.5h5.2A3.3 3.3 0 0 1 11.5 5.8v0a3.3 3.3 0 0 1-3.3 3.3H5.4V11.5" stroke="white" strokeWidth="1.6" strokeLinecap="round"/>
          </svg>
        </div>
        <div className="brand-text">
          <div className="pp-name">PolicyParse</div>
          <div className="pp-sub">v2.4 · Ops</div>
        </div>
      </div>
      <nav className="nav">
        <div className="nav-section">Workspace</div>
        <NavBtn id="dashboard" page={page} setPage={setPage} icon={<IconDashboard />} label="Dashboard" />
        <NavBtn id="process"   page={page} setPage={setPage} icon={<IconUpload />}    label="Process Policies" badge="3" />
        <NavBtn id="database"  page={page} setPage={setPage} icon={<IconDatabase />}  label="Database" badge="16" />
        <NavBtn id="coi"       page={page} setPage={setPage} icon={<IconCertificate />} label="Create COI" />

        <div className="nav-section">Insights</div>
        <NavBtn id="reports"   page={page} setPage={setPage} icon={<IconLayout />}    label="Reports" />
        <NavBtn id="audit"     page={page} setPage={setPage} icon={<IconHistory />}   label="Audit Log" />
      </nav>
      <div className="sidebar-footer">
        <button className="user-row" onClick={() => setPage("settings")}>
          <div className="avatar">MP</div>
          <div className="user-info">
            <b>Maya Patel</b>
            <span>Ops · Hartline Underwriting</span>
          </div>
          <IconSettings size={14} />
        </button>
      </div>
    </aside>
  );
}

function NavBtn({ id, page, setPage, icon, label, badge }) {
  return (
    <button
      className="nav-item"
      aria-current={page === id ? "page" : undefined}
      onClick={() => setPage(id)}
      title={label}
    >
      <span className="nav-icon">{icon}</span>
      <span className="nav-label">{label}</span>
      {badge ? <span className="nav-badge">{badge}</span> : null}
    </button>
  );
}

function TopNav({ page, setPage }) {
  return (
    <header className="topnav">
      <div className="brand-mark" style={{ padding: 0, height: "auto" }}>
        <div className="pp-logo">
          <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true">
            <path d="M3 2.5h5.2A3.3 3.3 0 0 1 11.5 5.8v0a3.3 3.3 0 0 1-3.3 3.3H5.4V11.5" stroke="white" strokeWidth="1.6" strokeLinecap="round"/>
          </svg>
        </div>
        <div className="pp-name" style={{ fontSize: 14 }}>PolicyParse</div>
      </div>
      <div className="nav-items-row">
        {[
          ["dashboard", "Dashboard"],
          ["process",   "Process"],
          ["database",  "Database"],
          ["coi",       "Create COI"],
        ].map(([id, label]) => (
          <button
            key={id}
            className="nav-item"
            aria-current={page === id ? "page" : undefined}
            onClick={() => setPage(id)}
            style={{ width: "auto" }}
          >
            {label}
          </button>
        ))}
      </div>
      <div style={{ flex: 1 }} />
      <Topbar embedded />
    </header>
  );
}

function Topbar({ embedded }) {
  return (
    <div className="topbar" style={embedded ? { border: "none", padding: 0, gap: 8, background: "transparent" } : null}>
      {!embedded && <SearchBar />}
      {!embedded && <div className="topbar-spacer" />}
      {embedded && <SearchBar />}
      <button className="iconbtn" title="Notifications">
        <IconBell size={16} />
        <span className="dot" />
      </button>
      <button className="iconbtn" title="Help">
        <IconShield size={16} />
      </button>
    </div>
  );
}

function SearchBar() {
  return (
    <div className="searchbar" tabIndex="0">
      <IconSearch size={14} />
      <span>Search policies, insureds, VINs…</span>
      <kbd>⌘K</kbd>
    </div>
  );
}

function PageHeader({ crumbs, title, actions }) {
  return (
    <div className="page-h">
      <div>
        {crumbs ? (
          <div className="crumbs">
            {crumbs.map((c, i) => <span key={i}>{c}</span>)}
          </div>
        ) : null}
        <h1>{title}</h1>
      </div>
      {actions ? <div className="h-actions">{actions}</div> : null}
    </div>
  );
}

Object.assign(window, { Sidebar, TopNav, Topbar, SearchBar, PageHeader });
