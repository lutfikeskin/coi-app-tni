// data.jsx — mock dataset for PolicyParse
// Exported via window assignment at the bottom

const CARRIERS = [
  { id: "progressive",  name: "Progressive Commercial",  naic: "24260" },
  { id: "great-west",   name: "Great West Casualty",     naic: "11371" },
  { id: "northland",    name: "Northland Insurance",     naic: "24228" },
  { id: "sentry",       name: "Sentry Select",           naic: "21180" },
  { id: "canal",        name: "Canal Insurance",         naic: "10464" },
  { id: "nationwide",   name: "Nationwide E&S",          naic: "32441" },
  { id: "berkley",      name: "Berkley Transportation",  naic: "29580" },
];

const POLICY_TYPES = [
  { key: "auto",   label: "Auto Liability" },
  { key: "cargo",  label: "Motor Truck Cargo" },
  { key: "phys",   label: "Physical Damage" },
  { key: "gl",     label: "General Liability" },
  { key: "wc",     label: "Workers Comp" },
];

const INSUREDS = [
  "Hartline Logistics LLC",
  "Sundown Freight Co",
  "Pinerock Transport Inc",
  "Meridian Cartage",
  "Granite State Trucking",
  "Blue Mesa Transit",
  "Iron Belt Carriers",
  "Pacific Crown Freight",
  "Cedar Valley Hauling",
  "Westwind Express LLC",
  "Riverbend Logistics",
  "Cascade Long Haul Inc",
  "Old Crossing Freight",
];

function makeDate(daysFromNow) {
  const d = new Date(2026, 4, 19); // May 19, 2026
  d.setDate(d.getDate() + daysFromNow);
  return d;
}
function fmt(d) {
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}
function fmtShort(d) {
  return d.toLocaleDateString("en-US", { month: "numeric", day: "numeric", year: "2-digit" });
}

const POLICIES = [
  { id: "PP-24-00012", insured: 0,  carrier: 0, type: "auto",  premium: 8245.00,  vehicles: 3, expIn: 12,  status: "active"  },
  { id: "PP-24-00118", insured: 1,  carrier: 1, type: "auto",  premium: 14580.50, vehicles: 5, expIn: 47,  status: "active"  },
  { id: "PP-24-00118-C", insured: 1, carrier: 1, type: "cargo", premium: 2400.00, vehicles: 5, expIn: 47, status: "active"  },
  { id: "PP-24-00203", insured: 2,  carrier: 2, type: "auto",  premium: 3120.75,  vehicles: 1, expIn: 89,  status: "active"  },
  { id: "PP-24-00207", insured: 3,  carrier: 3, type: "phys",  premium: 6890.00,  vehicles: 2, expIn: 134, status: "active"  },
  { id: "PP-24-00301", insured: 4,  carrier: 0, type: "auto",  premium: 11250.00, vehicles: 4, expIn: 22,  status: "active"  },
  { id: "PP-24-00301-G", insured: 4, carrier: 5, type: "gl",   premium: 1850.00,  vehicles: 4, expIn: 22, status: "active"  },
  { id: "PP-24-00422", insured: 5,  carrier: 4, type: "auto",  premium: 4680.20,  vehicles: 2, expIn: 168, status: "active"  },
  { id: "PP-24-00509", insured: 6,  carrier: 6, type: "auto",  premium: 9420.00,  vehicles: 3, expIn: 215, status: "active"  },
  { id: "PP-24-00610", insured: 7,  carrier: 1, type: "auto",  premium: 7320.00,  vehicles: 2, expIn: 3,   status: "expiring" },
  { id: "PP-24-00710", insured: 8,  carrier: 2, type: "auto",  premium: 5125.40,  vehicles: 1, expIn: 76,  status: "active"  },
  { id: "PP-24-00710-C", insured: 8, carrier: 2, type: "cargo", premium: 1980.00, vehicles: 1, expIn: 76,  status: "active"  },
  { id: "PP-23-00910", insured: 9,  carrier: 3, type: "auto",  premium: 6240.00,  vehicles: 2, expIn: -8,  status: "lapsed"  },
  { id: "PP-24-01001", insured: 10, carrier: 0, type: "phys",  premium: 3210.00,  vehicles: 1, expIn: 41,  status: "active"  },
  { id: "PP-24-01102", insured: 11, carrier: 5, type: "auto",  premium: 13720.00, vehicles: 6, expIn: 99,  status: "active"  },
  { id: "PP-24-01210", insured: 12, carrier: 4, type: "auto",  premium: 4990.00,  vehicles: 2, expIn: 56,  status: "active"  },
];

// stats derived
function stats() {
  const totalPolicies = POLICIES.length;
  const totalVehicles = POLICIES.reduce((s,p)=>s+p.vehicles, 0);
  const totalPremium = POLICIES.reduce((s,p)=>s+p.premium, 0);
  const expiring30 = POLICIES.filter(p => p.expIn >= 0 && p.expIn <= 30).length;
  const expiring60 = POLICIES.filter(p => p.expIn > 30 && p.expIn <= 60).length;
  const lapsed = POLICIES.filter(p => p.status === "lapsed").length;
  return { totalPolicies, totalVehicles, totalPremium, expiring30, expiring60, lapsed };
}

// Carrier breakdown
function byCarrier() {
  const m = {};
  POLICIES.forEach(p => { m[p.carrier] = (m[p.carrier]||0)+1; });
  return Object.entries(m)
    .map(([cidx, n]) => ({ carrier: CARRIERS[+cidx], n }))
    .sort((a,b)=>b.n-a.n);
}
function byType() {
  const m = {};
  POLICIES.forEach(p => { m[p.type] = (m[p.type]||0)+1; });
  return POLICY_TYPES
    .map(t => ({ type: t, n: m[t.key] || 0 }))
    .filter(x => x.n > 0);
}
function expirationTimeline() {
  // group expiring in next 6 months by month
  const months = [];
  const today = makeDate(0);
  for (let i = 0; i < 6; i++) {
    const m = new Date(today.getFullYear(), today.getMonth() + i, 1);
    const label = m.toLocaleDateString("en-US", { month: "short" });
    months.push({ label, monthIdx: m.getMonth(), year: m.getFullYear(), count: 0 });
  }
  POLICIES.forEach(p => {
    if (p.expIn < 0 || p.expIn > 184) return;
    const d = makeDate(p.expIn);
    months.forEach(mo => {
      if (mo.monthIdx === d.getMonth() && mo.year === d.getFullYear()) mo.count++;
    });
  });
  return months;
}

const ACTIVITY = [
  { id: 1, kind: "extract", who: "Maya Patel",   target: "PP-24-01210",     desc: "extracted from upload", time: "12m ago", tone: "brand" },
  { id: 2, kind: "coi",     who: "Maya Patel",   target: "COI #4218",        desc: "issued for Westwind Express LLC", time: "27m ago", tone: "ok" },
  { id: 3, kind: "flag",    who: "System",       target: "PP-24-00610",     desc: "flagged: expires in 3 days", time: "1h ago", tone: "warn" },
  { id: 4, kind: "edit",    who: "Sam Okafor",   target: "PP-24-00301-G",   desc: "edited 4 fields after review", time: "2h ago", tone: "" },
  { id: 5, kind: "extract", who: "Sam Okafor",   target: "PP-24-00118-C",   desc: "extracted from upload", time: "2h ago", tone: "brand" },
  { id: 6, kind: "lapse",   who: "System",       target: "PP-23-00910",     desc: "marked as lapsed", time: "yesterday", tone: "danger" },
  { id: 7, kind: "coi",     who: "Lina Park",    target: "COI #4217",        desc: "issued for Hartline Logistics", time: "yesterday", tone: "ok" },
  { id: 8, kind: "import",  who: "Maya Patel",   target: "8 PDFs",          desc: "uploaded for batch extraction", time: "yesterday", tone: "brand" },
];

// Queue (processing page)
const QUEUE = [
  { id: "q1", file: "great_west_98232_renewal.pdf",     status: "review",    pages: 14, conf: 96 },
  { id: "q2", file: "progressive_HARTLINE_2026.pdf",    status: "review",    pages: 22, conf: 94 },
  { id: "q3", file: "northland_PIN_12001.pdf",          status: "extracting", pages: 18, conf: null, progress: 64 },
  { id: "q4", file: "canal_blue_mesa_2026.pdf",         status: "queued",     pages: 0,  conf: null },
  { id: "q5", file: "sentry_iron_belt.pdf",             status: "queued",     pages: 0,  conf: null },
  { id: "q6", file: "berkley_pacific_crown.pdf",        status: "done",       pages: 16, conf: 98 },
];

// Sample extracted fields (for the review pane)
const EXTRACTED = {
  policyholder: [
    { k: "Insured Name",  v: "Hartline Logistics LLC",         conf: 99 },
    { k: "DBA",           v: "Hartline Freight",               conf: 92 },
    { k: "DOT Number",    v: "2884512",                        conf: 99 },
    { k: "MC Number",     v: "MC-995412",                      conf: 98 },
    { k: "FEIN",          v: "87-2104883",                     conf: 96 },
    { k: "Mailing Addr.", v: "412 Industrial Pkwy, Joliet IL 60433", conf: 94 },
  ],
  policy: [
    { k: "Policy #",      v: "06823-9921-04",                  conf: 99 },
    { k: "Carrier",       v: "Progressive Commercial",         conf: 99 },
    { k: "NAIC",          v: "24260",                          conf: 99 },
    { k: "Effective",     v: "06/01/2026",                     conf: 98 },
    { k: "Expiration",    v: "06/01/2027",                     conf: 98 },
    { k: "Premium",       v: "$8,245.00",                      conf: 97 },
    { k: "Form Type",     v: "MCS-90 included",                conf: 88, flag: true },
  ],
  coverage: [
    { k: "Auto Liability", v: "$1,000,000 CSL",                conf: 96 },
    { k: "Cargo",          v: "$100,000",                       conf: 94 },
    { k: "Phys. Damage",   v: "ACV — $1,000 deductible",        conf: 91 },
    { k: "Trailer Interchange", v: "$50,000",                   conf: 76, flag: true },
    { k: "Uninsured Motorist",  v: "Rejected (signed)",         conf: 84 },
  ],
  vehicles: [
    { k: "Vehicle 1",  v: "2022 Freightliner Cascadia • VIN 3AKJHHDR4NSNT2310", conf: 95 },
    { k: "Vehicle 2",  v: "2021 Peterbilt 579 • VIN 1XPBDP9XALD712304",        conf: 94 },
    { k: "Vehicle 3",  v: "2023 Kenworth T680 • VIN 1XKYDP9X3PJ523112",        conf: 96 },
  ],
};

Object.assign(window, {
  CARRIERS, POLICY_TYPES, INSUREDS, POLICIES,
  ACTIVITY, QUEUE, EXTRACTED,
  ppStats: stats, byCarrier, byType, expirationTimeline,
  makeDate, fmt, fmtShort,
});
