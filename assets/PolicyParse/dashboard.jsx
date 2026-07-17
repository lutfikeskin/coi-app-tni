// dashboard.jsx — three layout variations:
//   "strip"    KPI strip at top, then alerts, then analytics, then activity
//   "spatial"  KPIs left/top, activity sidebar, analytics centered
//   "timeline" timeline-first; alerts + analytics secondary

function Dashboard({ layout = "strip", setPage }) {
  const s = ppStats();

  const kpis = [
  { label: "Total Policies", val: s.totalPolicies, delta: "+2", deltaDir: "up", sub: "MoM", spark: SparkA },
  { label: "Vehicles Insured", val: s.totalVehicles, delta: "+4", deltaDir: "up", sub: "active fleet", spark: SparkB },
  { label: "Annual Premium", val: "$" + s.totalPremium.toLocaleString("en-US", { maximumFractionDigits: 0 }), delta: "+3.1%", deltaDir: "up", sub: "in-force", spark: SparkC, brand: true },
  { label: "Expiring ≤ 30 d", val: s.expiring30, delta: s.lapsed ? `${s.lapsed} lapsed` : "0 lapsed", deltaDir: s.lapsed ? "down" : "up", sub: "needs renewal", spark: SparkD, warn: true }];


  if (layout === "timeline") {
    return (
      <>
        <PageHeader
          crumbs={["Workspace", "Dashboard"]}
          title="Good morning, Maya"
          actions={<>
            <button className="btn"><IconRefresh size={14} /> Refresh</button>
            <button className="btn primary" onClick={() => setPage("process")}><IconPlus size={14} /> Process policies</button>
          </>} />

        <ExpirationTimelineCard wide />
        <div className="kpi-grid">{kpis.map((k, i) => <KPI key={i} {...k} />)}</div>
        <AlertsRow />
        <div className="chart-grid">
          <CarrierCard />
          <TypeMixCard />
        </div>
        <ActivityCard />
      </>);

  }

  if (layout === "spatial") {
    return (
      <>
        <PageHeader
          crumbs={["Workspace", "Dashboard"]}
          title="Good morning, Maya"
          actions={<>
            <button className="btn"><IconRefresh size={14} /> Refresh</button>
            <button className="btn primary" onClick={() => setPage("process")}><IconPlus size={14} /> Process policies</button>
          </>} />

        <div className="dash-layout-spatial">
          <div style={{ display: "flex", flexDirection: "column", gap: "var(--gap)" }}>
            <div className="kpi-grid" style={{ gridTemplateColumns: "repeat(2, 1fr)" }}>
              {kpis.map((k, i) => <KPI key={i} {...k} />)}
            </div>
            <AlertsRow />
            <ExpirationTimelineCard />
            <div className="chart-grid">
              <CarrierCard />
              <TypeMixCard />
            </div>
          </div>
          <div style={{ position: "sticky", top: 0 }}>
            <ActivityCard compact />
          </div>
        </div>
      </>);

  }

  // default — "strip"
  return (
    <>
      <PageHeader
        crumbs={["Workspace", "Dashboard"]}
        title="Good morning, Maya"
        actions={<>
          <button className="btn"><IconRefresh size={14} /> Refresh</button>
          <button className="btn primary" onClick={() => setPage("process")}><IconPlus size={14} /> Process policies</button>
        </>} />

      <div className="kpi-grid">{kpis.map((k, i) => <KPI key={i} {...k} />)}</div>
      <AlertsRow />
      <div className="chart-grid">
        <CarrierCard />
        <ExpirationTimelineCard />
      </div>
      <div className="chart-grid">
        <TypeMixCard />
        <ActivityCard />
      </div>
    </>);

}

function KPI({ label, val, delta, deltaDir, sub, spark: Spark, warn, brand }) {
  return (
    <div className={`kpi ${brand ? "brand" : ""}`} style={{ backgroundColor: "rgb(255, 255, 255)" }}>
      <div className="k-label">
        <span>{label}</span>
        {warn ? <span className="k-tag">Watch</span> : null}
      </div>
      <div className="k-val">{val}</div>
      <div className="k-foot">
        <span className={`delta ${deltaDir}`}>
          {deltaDir === "up" ? <IconUp size={11} /> : <IconDown size={11} />}
          {delta}
        </span>
        <span className="sep">·</span>
        <span>{sub}</span>
      </div>
      {Spark ? <Spark className="spark" /> : null}
    </div>);

}

// ── Sparklines ─────────────────────────────────────────────────────────────
function spark(path, c1 = "var(--brand)", c2 = "var(--brand-soft)") {
  return ({ className }) =>
  <svg className={className} viewBox="0 0 90 38" preserveAspectRatio="none">
      <defs>
        <linearGradient id={`g-${path.length}`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stopColor={c1} stopOpacity="0.18" />
          <stop offset="100%" stopColor={c1} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={`${path} L90,38 L0,38 Z`} fill={`url(#g-${path.length})`} />
      <path d={path} fill="none" stroke={c1} strokeWidth="1.5" />
    </svg>;

}
const SparkA = spark("M0,28 L12,24 L24,26 L36,18 L48,20 L60,14 L72,10 L90,6");
const SparkB = spark("M0,22 L12,24 L24,18 L36,20 L48,12 L60,16 L72,10 L90,8");
const SparkC = spark("M0,30 L12,26 L24,22 L36,24 L48,16 L60,14 L72,10 L90,6");
const SparkD = spark("M0,10 L12,14 L24,12 L36,16 L48,20 L60,18 L72,24 L90,28", "oklch(0.65 0.16 80)");

// ── Alerts ────────────────────────────────────────────────────────────────
function AlertsRow() {
  return (
    <div className="alert-grid">
      <div className="alert danger">
        <div className="a-icon"><IconAlert size={16} /></div>
        <div className="a-body">
          <b>1 policy lapsed</b>
          <div style={{ color: "var(--ink-2)" }}>PP-23-00910 · Cedar Valley Hauling</div>
          <small>Lapsed 8 days ago — confirm renewal status with carrier</small>
        </div>
      </div>
      <div className="alert warn">
        <div className="a-icon"><IconClock size={16} /></div>
        <div className="a-body">
          <b>2 policies expire within 30 days</b>
          <div style={{ color: "var(--ink-2)" }}>PP-24-00610 · Pacific Crown Freight (3 d)</div>
          <small>+ 1 more in 12 days · 14 vehicles affected</small>
        </div>
      </div>
      <div className="alert ok">
        <div className="a-icon"><IconCheck size={16} /></div>
        <div className="a-body">
          <b>Extraction pipeline healthy</b>
          <div style={{ color: "var(--ink-2)" }}>94% avg confidence · 0 errors today</div>
          <small>$1.24 / 47 docs · daily budget 38% used</small>
        </div>
      </div>
    </div>);

}

// ── Carrier breakdown ─────────────────────────────────────────────────────
function CarrierCard() {
  const rows = byCarrier();
  const max = Math.max(...rows.map((r) => r.n));
  return (
    <div className="card">
      <div className="card-h">
        <h3>Policies by Carrier</h3>
        <div className="h-spacer" />
        <span className="h-meta">{rows.length} carriers</span>
      </div>
      <div className="card-body">
        <div className="bar-list">
          {rows.map((r, i) =>
          <div className="bar-row" key={r.carrier.id}>
              <div className="bar-label">{r.carrier.name}</div>
              <div className="bar-track">
                <div className="bar-fill" style={{
                width: `${r.n / max * 100}%`,
                background: i === 0 ? "var(--brand)" :
                i === 1 ? "oklch(0.5 0.14 254)" :
                i === 2 ? "oklch(0.58 0.12 254)" :
                "oklch(0.65 0.08 254)"
              }} />
              </div>
              <div className="bar-val">{r.n}</div>
            </div>
          )}
        </div>
      </div>
    </div>);

}

// ── Policy-type mix donut ─────────────────────────────────────────────────
function TypeMixCard() {
  const items = byType();
  const total = items.reduce((s, x) => s + x.n, 0);
  const palette = ["var(--brand)", "oklch(0.5 0.14 254)", "oklch(0.6 0.12 254)", "oklch(0.68 0.1 254)", "oklch(0.76 0.08 254)"];
  // build pie
  let acc = 0;
  const r = 36,c = 50;
  const segs = items.map((it, i) => {
    const frac = it.n / total;
    const start = acc;acc += frac;
    const end = acc;
    const a0 = start * 2 * Math.PI - Math.PI / 2;
    const a1 = end * 2 * Math.PI - Math.PI / 2;
    const x0 = c + r * Math.cos(a0),y0 = c + r * Math.sin(a0);
    const x1 = c + r * Math.cos(a1),y1 = c + r * Math.sin(a1);
    const large = end - start > 0.5 ? 1 : 0;
    const d = `M${c},${c} L${x0},${y0} A${r},${r} 0 ${large} 1 ${x1},${y1} Z`;
    return { d, color: palette[i % palette.length], it };
  });
  return (
    <div className="card">
      <div className="card-h">
        <h3>Coverage Mix</h3>
        <div className="h-spacer" />
        <span className="h-meta">{total} policies</span>
      </div>
      <div className="card-body">
        <div className="donut-wrap">
          <svg width="124" height="124" viewBox="0 0 100 100">
            {segs.map((s, i) => <path key={i} d={s.d} fill={s.color} />)}
            <circle cx="50" cy="50" r="20" fill="var(--bg-elev)" />
            <text x="50" y="48" textAnchor="middle" fontSize="13" fontWeight="600" fill="var(--ink-1)" fontFamily="var(--font-mono)">{total}</text>
            <text x="50" y="60" textAnchor="middle" fontSize="6" fill="var(--ink-3)" letterSpacing="1">POLICIES</text>
          </svg>
          <div className="donut-legend">
            {items.map((it, i) =>
            <div className="leg" key={it.type.key}>
                <span className="swatch" style={{ background: palette[i % palette.length] }} />
                <span>{it.type.label}</span>
                <b>{it.n}</b>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>);

}

// ── Expiration timeline ───────────────────────────────────────────────────
function ExpirationTimelineCard({ wide }) {
  const months = expirationTimeline();
  // Get expiring policies for the bars
  const expiring = POLICIES.
  filter((p) => p.expIn >= 0 && p.expIn <= 184).
  sort((a, b) => a.expIn - b.expIn).
  slice(0, wide ? 9 : 6);

  return (
    <div className="card">
      <div className="card-h">
        <h3>Expiration Timeline · Next 6 Months</h3>
        <div className="h-spacer" />
        <span className="h-meta">{months.reduce((s, m) => s + m.count, 0)} renewals</span>
      </div>
      <div className="card-body">
        <div className="tl-axis">
          <div>Policy</div>
          <div className="ticks">
            {months.map((m, i) => <span key={i}>{m.label}</span>)}
          </div>
          <div style={{ textAlign: "right" }}>Days</div>
        </div>
        <div className="timeline">
          {expiring.map((p) => {
            const insured = INSUREDS[p.insured];
            const days = p.expIn;
            const left = Math.max(0, Math.min(100, days / 184 * 100));
            const tone = days <= 30 ? "var(--danger)" : days <= 60 ? "var(--warn)" : "var(--brand)";
            return (
              <div className="tl-row" key={p.id}>
                <div className="tl-name">
                  {insured.split(" ").slice(0, 2).join(" ")}
                  <small>{p.id}</small>
                </div>
                <div className="tl-bar">
                  <div className="tl-bar-fill" style={{
                    left: 0, width: `${left}%`,
                    background: `linear-gradient(90deg, ${tone}, ${tone})`
                  }}>
                    {left > 12 ? CARRIERS[p.carrier].name.split(" ")[0] : null}
                  </div>
                </div>
                <div className="tl-days">{days >= 0 ? `${days}d` : `lapsed`}</div>
              </div>);

          })}
        </div>
      </div>
    </div>);

}

// ── Activity ──────────────────────────────────────────────────────────────
function ActivityCard({ compact }) {
  const items = compact ? ACTIVITY.slice(0, 6) : ACTIVITY;
  const iconFor = (k) => {
    if (k === "extract") return <IconSparkles size={12} />;
    if (k === "coi") return <IconCertificate size={12} />;
    if (k === "flag") return <IconFlag size={12} />;
    if (k === "edit") return <IconEdit size={12} />;
    if (k === "lapse") return <IconAlert size={12} />;
    if (k === "import") return <IconUpload size={12} />;
    return <IconClock size={12} />;
  };
  return (
    <div className="card">
      <div className="card-h">
        <h3>Recent Activity</h3>
        <div className="h-spacer" />
        <button className="btn ghost sm">View all <IconChevR size={12} /></button>
      </div>
      <div className="card-body" style={{ paddingTop: 4, paddingBottom: 8 }}>
        <div className="activity-list">
          {items.map((a) =>
          <div className={`act ${a.tone || ""}`} key={a.id}>
              <div className="act-icon">{iconFor(a.kind)}</div>
              <div>
                <b>{a.who}</b> {a.desc} <b style={{ fontFamily: "var(--font-mono)", fontSize: 12 }}>{a.target}</b>
                <div className="act-meta">
                  {a.kind === "extract" ? "Confidence 94% · 0 fields flagged" :
                a.kind === "coi" ? "Sent to certificate holder" :
                a.kind === "flag" ? "Auto-flagged by system" :
                a.kind === "edit" ? "All fields confirmed" :
                a.kind === "lapse" ? "No renewal received" :
                a.kind === "import" ? "Batch processing complete" : ""}
                </div>
              </div>
              <div className="act-time">{a.time}</div>
            </div>
          )}
        </div>
      </div>
    </div>);

}

Object.assign(window, {
  Dashboard, KPI, AlertsRow, CarrierCard, TypeMixCard,
  ExpirationTimelineCard, ActivityCard
});