// coi.jsx — Create COI: stepper form with live preview

function CoiPage() {
  const [step, setStep] = React.useState(1);
  const [policyId, setPolicyId] = React.useState("PP-24-00012");
  const [holder, setHolder] = React.useState({
    name: "Walmart Stores Inc — Distribution 6024",
    addr: "1010 Bentonville Way",
    city: "Bentonville, AR 72716",
    contact: "shipping@walmart.com"
  });
  const [description, setDescription] = React.useState("Re: Shipments tendered under MC-995412. Certificate holder is named as additional insured per attached endorsement form CA 20 48.");
  const [addInsured, setAddInsured] = React.useState(true);
  const [waiver, setWaiver] = React.useState(true);
  const [primary, setPrimary] = React.useState(false);
  const [acord, setAcord] = React.useState("25");

  const policy = POLICIES.find(p => p.id === policyId) || POLICIES[1];
  const carrier = CARRIERS[policy.carrier];
  const insuredName = INSUREDS[policy.insured];

  return (
    <>
      <PageHeader
        crumbs={["Workspace", "Create COI"]}
        title="Create Certificate of Insurance"
        actions={<>
          <button className="btn"><IconHistory size={14}/> Past COIs</button>
          <button className="btn"><IconCopy size={14}/> Duplicate previous</button>
        </>}
      />

      <div className="stepper">
        <Step n={1} done={step > 1} active={step === 1} label="Source policy"/>
        <Step n={2} done={step > 2} active={step === 2} label="Certificate holder"/>
        <Step n={3} done={step > 3} active={step === 3} label="Coverage details"/>
        <Step n={4} active={step === 4} label="Review & send"/>
      </div>

      <div className="coi-layout">
        <div className="card">
          <div className="card-h">
            <h3>{
              step === 1 ? "Select source policy" :
              step === 2 ? "Certificate holder details" :
              step === 3 ? "Coverage flags & description" :
              "Review & send"
            }</h3>
            <div className="h-spacer"/>
            <span className="h-meta">Step {step} of 4</span>
          </div>

          <div className="card-body" style={{display:"flex", flexDirection:"column", gap: 14}}>
            {step === 1 && (
              <>
                <div className="field">
                  <label className="field-label">Policy</label>
                  <select className="input" value={policyId} onChange={e=>setPolicyId(e.target.value)}>
                    {POLICIES.filter(p=>p.status==="active").map(p =>
                      <option key={p.id} value={p.id}>
                        {p.id} — {INSUREDS[p.insured]} · {CARRIERS[p.carrier].name}
                      </option>
                    )}
                  </select>
                </div>

                <div className="card" style={{background:"var(--surface-2)", border:"1px solid var(--border)"}}>
                  <div style={{padding: 12, display:"grid", gridTemplateColumns:"1fr 1fr", gap: 12, fontSize: 12}}>
                    <KV label="Named Insured" v={insuredName}/>
                    <KV label="Carrier (NAIC)" v={`${carrier.name} (${carrier.naic})`}/>
                    <KV label="Effective" v={fmt(makeDate(policy.expIn - 365))}/>
                    <KV label="Expires" v={fmt(makeDate(policy.expIn))}/>
                    <KV label="Vehicles" v={`${policy.vehicles} scheduled`}/>
                    <KV label="Auto Liability" v="$1,000,000 CSL"/>
                  </div>
                </div>

                <div className="field">
                  <label className="field-label">Form</label>
                  <div className="seg">
                    <button className={acord==="25"?"active":""} onClick={()=>setAcord("25")}>ACORD 25</button>
                    <button className={acord==="25e"?"active":""} onClick={()=>setAcord("25e")}>ACORD 25 (extended)</button>
                    <button className={acord==="855"?"active":""} onClick={()=>setAcord("855")}>ACORD 855 (Trucking)</button>
                  </div>
                </div>
              </>
            )}

            {step === 2 && (
              <>
                <div className="field">
                  <label className="field-label">Holder name</label>
                  <input className="input" value={holder.name} onChange={e=>setHolder({...holder, name:e.target.value})}/>
                </div>
                <div className="field-row" style={{gridTemplateColumns:"1fr 1fr"}}>
                  <div className="field">
                    <label className="field-label">Street</label>
                    <input className="input" value={holder.addr} onChange={e=>setHolder({...holder, addr:e.target.value})}/>
                  </div>
                  <div className="field">
                    <label className="field-label">City, State, ZIP</label>
                    <input className="input" value={holder.city} onChange={e=>setHolder({...holder, city:e.target.value})}/>
                  </div>
                </div>
                <div className="field">
                  <label className="field-label">Contact / Email</label>
                  <input className="input" value={holder.contact} onChange={e=>setHolder({...holder, contact:e.target.value})}/>
                </div>
                <div style={{padding: 10, background: "var(--brand-soft)", borderRadius: "var(--r-md)", display:"flex", gap: 10, alignItems:"flex-start", fontSize: 12}}>
                  <IconSparkles size={14} style={{color:"var(--brand)", marginTop: 2, flexShrink: 0}}/>
                  <div>
                    <b style={{color:"var(--brand-ink)"}}>Recently used holders</b>
                    <div style={{marginTop: 6, display:"flex", flexWrap:"wrap", gap: 6}}>
                      {["FedEx Ground", "Amazon Logistics", "Walmart Stores Inc", "C.H. Robinson", "XPO Logistics"].map(h =>
                        <button key={h} className="chip" style={{height:24, fontSize: 11.5}}>{h}</button>
                      )}
                    </div>
                  </div>
                </div>
              </>
            )}

            {step === 3 && (
              <>
                <div className="field">
                  <label className="field-label">Description of operations / additional remarks</label>
                  <textarea className="input" rows={5} value={description} onChange={e=>setDescription(e.target.value)}/>
                  <div style={{fontSize: 11, color: "var(--ink-3)"}}>{description.length} / 800 characters</div>
                </div>

                <div>
                  <div className="field-label" style={{marginBottom: 8}}>Endorsements</div>
                  <Check label="Additional Insured (CA 20 48 / blanket)" v={addInsured} onChange={setAddInsured}/>
                  <Check label="Waiver of Subrogation" v={waiver} onChange={setWaiver}/>
                  <Check label="Primary & Non-Contributory" v={primary} onChange={setPrimary}/>
                </div>
              </>
            )}

            {step === 4 && (
              <>
                <div style={{display:"flex", alignItems:"flex-start", gap: 10, padding: 12, background: "var(--ok-soft)", borderRadius: "var(--r-md)", border: "1px solid color-mix(in oklch, var(--ok) 25%, transparent)"}}>
                  <IconCheck size={16} style={{color:"var(--ok)", marginTop:1, flexShrink:0}}/>
                  <div style={{fontSize: 12.5}}>
                    <b>Ready to issue</b>
                    <div style={{color:"var(--ink-2)", marginTop: 2}}>ACORD {acord} · {policy.id} · {addInsured ? "AI ✓ " : ""}{waiver ? "WoS ✓ " : ""}{primary ? "P&NC ✓" : ""}</div>
                  </div>
                </div>

                <div className="field">
                  <label className="field-label">Send to</label>
                  <input className="input" defaultValue={holder.contact}/>
                </div>
                <div className="field">
                  <label className="field-label">CC</label>
                  <input className="input" placeholder="optional, comma-separated"/>
                </div>
                <Check label="Save signed PDF copy to policy file" v={true} onChange={()=>{}}/>
                <Check label="Log delivery in audit trail" v={true} onChange={()=>{}}/>
              </>
            )}
          </div>

          <div style={{
            padding: "10px 14px", borderTop:"1px solid var(--border)",
            display:"flex", justifyContent:"space-between", gap: 8
          }}>
            <button className="btn ghost" disabled={step === 1} onClick={()=>setStep(s => Math.max(1, s-1))}>
              <IconChevL size={12}/> Back
            </button>
            {step < 4 ? (
              <button className="btn primary" onClick={()=>setStep(s => Math.min(4, s+1))}>
                Continue <IconChevR size={12}/>
              </button>
            ) : (
              <button className="btn primary"><IconCertificate size={14}/> Issue COI</button>
            )}
          </div>
        </div>

        <div className="coi-preview">
          <div className="panel-h">
            <b>Live preview</b>
            <span style={{color:"var(--ink-3)"}}>ACORD {acord}</span>
            <div className="h-spacer"/>
            <button className="btn ghost sm"><IconDownload size={12}/> PDF</button>
          </div>
          <CoiPdfPreview
            policy={policy} carrier={carrier} insured={insuredName}
            holder={holder} description={description}
            addInsured={addInsured} waiver={waiver} primary={primary}
          />
        </div>
      </div>
    </>
  );
}

function Step({ n, active, done, label }) {
  return (
    <div className={`step ${active ? "active" : ""} ${done ? "done" : ""}`}>
      <span className="step-num">{done ? <IconCheck size={10}/> : n}</span>
      <span>{label}</span>
    </div>
  );
}

function KV({ label, v }) {
  return (
    <div>
      <div className="field-label" style={{marginBottom: 2}}>{label}</div>
      <div style={{fontSize: 12.5, color:"var(--ink-1)", fontWeight: 500}}>{v}</div>
    </div>
  );
}

function Check({ label, v, onChange }) {
  return (
    <label style={{display:"flex", alignItems:"center", gap: 9, padding: "5px 0", fontSize: 12.5, cursor: "default"}}
           onClick={() => onChange(!v)}>
      <span className={`chk ${v ? "checked" : ""}`}>{v ? <IconCheck size={10}/> : null}</span>
      {label}
    </label>
  );
}

function CoiPdfPreview({ policy, carrier, insured, holder, description, addInsured, waiver, primary }) {
  const eff = fmt(makeDate(policy.expIn - 365));
  const exp = fmt(makeDate(policy.expIn));
  return (
    <div className="coi-pdf">
      <div style={{display:"flex", justifyContent:"space-between", alignItems:"flex-start", borderBottom:"1px solid var(--ink-1)", paddingBottom:4, marginBottom:8}}>
        <div>
          <h4 style={{textAlign:"left"}}>CERTIFICATE OF LIABILITY INSURANCE</h4>
          <div style={{fontSize: 7.5, color:"var(--ink-3)"}}>DATE (MM/DD/YYYY): <span className="fill">05/19/2026</span></div>
        </div>
        <div style={{textAlign:"right", fontSize: 7, color: "var(--ink-3)"}}>ACORD 25 (2016/03)</div>
      </div>

      <div style={{fontSize: 7.5, color: "var(--ink-3)", marginBottom: 8, lineHeight: 1.35}}>
        THIS CERTIFICATE IS ISSUED AS A MATTER OF INFORMATION ONLY AND CONFERS NO RIGHTS UPON THE CERTIFICATE HOLDER. THIS
        CERTIFICATE DOES NOT AFFIRMATIVELY OR NEGATIVELY AMEND, EXTEND OR ALTER THE COVERAGE AFFORDED BY THE POLICIES BELOW.
      </div>

      <table style={{marginBottom: 6}}>
        <tbody>
          <tr>
            <td style={{width:"55%"}}>
              <div className="coi-fld-label">PRODUCER</div>
              <div className="fill">PolicyParse Insurance Services</div>
              <div>200 W Madison St, Ste 1500</div>
              <div>Chicago, IL 60606</div>
            </td>
            <td>
              <div className="coi-fld-label">CONTACT</div>
              <div>Maya Patel</div>
              <div style={{fontSize:7.5}}>PHONE · (312) 555-0148 / EMAIL · maya@policyparse.io</div>
            </td>
          </tr>
          <tr>
            <td>
              <div className="coi-fld-label">INSURED</div>
              <div className="fill">{insured}</div>
              <div>412 Industrial Pkwy, Joliet IL 60433</div>
            </td>
            <td>
              <div className="coi-fld-label">INSURER A · {carrier.name}</div>
              <div style={{fontSize:7.5}}>NAIC # <span className="fill">{carrier.naic}</span></div>
            </td>
          </tr>
        </tbody>
      </table>

      <div style={{fontSize:8.5, marginBottom: 4}}>
        <b>COVERAGES</b> · CERTIFICATE NUMBER: <span className="fill">COI-4219</span> · REVISION NUMBER: 0
      </div>

      <table>
        <thead>
          <tr>
            <th style={{width:"6%"}}>INSR</th>
            <th style={{width:"34%"}}>TYPE OF INSURANCE</th>
            <th style={{width:"18%"}}>POLICY NUMBER</th>
            <th style={{width:"14%"}}>EFFECTIVE</th>
            <th style={{width:"14%"}}>EXPIRATION</th>
            <th style={{width:"14%"}}>LIMITS</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>A</td>
            <td>
              <b>Commercial Auto Liability</b>
              <div style={{fontSize:7.5, color:"var(--ink-3)"}}>{addInsured && "✓ Additional Insured  "}{waiver && "✓ Waiver of Subrog.  "}{primary && "✓ Primary/NC"}</div>
            </td>
            <td className="fill">{policy.id}</td>
            <td className="fill">{eff}</td>
            <td className="fill">{exp}</td>
            <td className="fill">$1,000,000 CSL</td>
          </tr>
          <tr>
            <td>A</td>
            <td>Motor Truck Cargo</td>
            <td className="fill">{policy.id}</td>
            <td className="fill">{eff}</td>
            <td className="fill">{exp}</td>
            <td className="fill">$100,000</td>
          </tr>
          <tr style={{color:"var(--ink-4)"}}>
            <td>—</td>
            <td>General Liability</td>
            <td colSpan={4}>— not included on this certificate —</td>
          </tr>
        </tbody>
      </table>

      <div style={{marginTop:6}}>
        <div className="coi-fld-label">DESCRIPTION OF OPERATIONS / LOCATIONS / VEHICLES</div>
        <div style={{minHeight: 60, padding: 4, fontSize: 8, lineHeight: 1.45}} className="fill">
          {description}
        </div>
      </div>

      <table style={{marginTop: 6}}>
        <tbody>
          <tr>
            <td style={{width:"60%"}}>
              <div className="coi-fld-label">CERTIFICATE HOLDER</div>
              <div className="fill" style={{fontWeight:600}}>{holder.name}</div>
              <div>{holder.addr}</div>
              <div>{holder.city}</div>
            </td>
            <td>
              <div className="coi-fld-label">CANCELLATION</div>
              <div style={{fontSize: 7.5, lineHeight:1.4}}>
                SHOULD ANY OF THE ABOVE DESCRIBED POLICIES BE CANCELLED BEFORE THE EXPIRATION DATE THEREOF, NOTICE WILL BE DELIVERED IN ACCORDANCE WITH THE POLICY PROVISIONS.
              </div>
              <div style={{marginTop:8, fontSize:7.5}}>AUTHORIZED REPRESENTATIVE</div>
              <div style={{borderBottom: "1px solid var(--ink-3)", paddingBottom: 12, fontStyle:"italic", color:"var(--brand-ink)"}}>M. Patel</div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  );
}

Object.assign(window, { CoiPage, CoiPdfPreview });
