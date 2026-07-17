// icons.jsx — inline SVGs for PolicyParse. Tabler-style, 1.5 stroke.
// All take optional size prop.

const Icon = ({ d, size = 16, fill = false, ...rest }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill={fill ? "currentColor" : "none"} stroke={fill ? "none" : "currentColor"} strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" {...rest}>{d}</svg>
);

const IconDashboard = (p) => <Icon {...p} d={<><rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/></>} />;
const IconUpload    = (p) => <Icon {...p} d={<><path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/><path d="M12 3v13"/><path d="M7 8l5-5 5 5"/></>} />;
const IconDatabase  = (p) => <Icon {...p} d={<><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/></>} />;
const IconCertificate = (p) => <Icon {...p} d={<><path d="M5 4h14v12a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2z"/><circle cx="12" cy="11" r="2.5"/><path d="M10 13l-1.5 4 3.5-2 3.5 2-1.5-4"/></>} />;
const IconSettings  = (p) => <Icon {...p} d={<><path d="M10.3 3.4a1.7 1.7 0 0 1 3.4 0l.1.6a1.7 1.7 0 0 0 2.6 1.1l.5-.3a1.7 1.7 0 0 1 2.4 2.4l-.3.5a1.7 1.7 0 0 0 1.1 2.6l.6.1a1.7 1.7 0 0 1 0 3.4l-.6.1a1.7 1.7 0 0 0-1.1 2.6l.3.5a1.7 1.7 0 0 1-2.4 2.4l-.5-.3a1.7 1.7 0 0 0-2.6 1.1l-.1.6a1.7 1.7 0 0 1-3.4 0l-.1-.6a1.7 1.7 0 0 0-2.6-1.1l-.5.3a1.7 1.7 0 0 1-2.4-2.4l.3-.5a1.7 1.7 0 0 0-1.1-2.6l-.6-.1a1.7 1.7 0 0 1 0-3.4l.6-.1a1.7 1.7 0 0 0 1.1-2.6l-.3-.5a1.7 1.7 0 0 1 2.4-2.4l.5.3a1.7 1.7 0 0 0 2.6-1.1z"/><circle cx="12" cy="12" r="3"/></>} />;
const IconSearch    = (p) => <Icon {...p} d={<><circle cx="11" cy="11" r="6"/><path d="M20 20l-3.5-3.5"/></>} />;
const IconBell      = (p) => <Icon {...p} d={<><path d="M6 9a6 6 0 0 1 12 0c0 4 1.5 6 1.5 6h-15S6 13 6 9z"/><path d="M10 19a2 2 0 0 0 4 0"/></>} />;
const IconFile      = (p) => <Icon {...p} d={<><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/></>} />;
const IconCheck     = (p) => <Icon {...p} d={<path d="M5 12l4.5 4.5L19 7"/>} />;
const IconAlert     = (p) => <Icon {...p} d={<><path d="M12 3 2 20h20z"/><path d="M12 10v4"/><circle cx="12" cy="17.5" r="0.5" fill="currentColor"/></>} />;
const IconClock     = (p) => <Icon {...p} d={<><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></>} />;
const IconTruck     = (p) => <Icon {...p} d={<><path d="M3 17V6h11v11"/><path d="M14 9h4l3 4v4h-7"/><circle cx="7" cy="18" r="2"/><circle cx="17" cy="18" r="2"/></>} />;
const IconCoin      = (p) => <Icon {...p} d={<><circle cx="12" cy="12" r="9"/><path d="M15 9.5c-.7-.9-1.9-1.5-3.2-1.5-1.8 0-3.3 1-3.3 2.3 0 1.4 1.6 1.9 3.3 2.4s3.3 1 3.3 2.4c0 1.3-1.5 2.3-3.3 2.3-1.3 0-2.5-.6-3.2-1.5"/><path d="M12 5v2M12 17v2"/></>} />;
const IconUp        = (p) => <Icon {...p} d={<path d="M7 14l5-5 5 5"/>} />;
const IconDown      = (p) => <Icon {...p} d={<path d="M7 10l5 5 5-5"/>} />;
const IconChevR     = (p) => <Icon {...p} d={<path d="M9 6l6 6-6 6"/>} />;
const IconChevL     = (p) => <Icon {...p} d={<path d="M15 6l-6 6 6 6"/>} />;
const IconChevD     = (p) => <Icon {...p} d={<path d="M6 9l6 6 6-6"/>} />;
const IconPlus      = (p) => <Icon {...p} d={<><path d="M12 5v14"/><path d="M5 12h14"/></>} />;
const IconMore      = (p) => <Icon {...p} d={<><circle cx="6" cy="12" r="1" fill="currentColor"/><circle cx="12" cy="12" r="1" fill="currentColor"/><circle cx="18" cy="12" r="1" fill="currentColor"/></>} />;
const IconFilter    = (p) => <Icon {...p} d={<path d="M4 5h16l-6 8v6l-4-2v-4z"/>} />;
const IconDownload  = (p) => <Icon {...p} d={<><path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/><path d="M7 11l5 5 5-5"/><path d="M12 3v13"/></>} />;
const IconExport    = (p) => <Icon {...p} d={<><path d="M9 4H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"/><path d="M14 4h6v6"/><path d="M10 14L20 4"/></>} />;
const IconCopy      = (p) => <Icon {...p} d={<><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M4 16V6a2 2 0 0 1 2-2h10"/></>} />;
const IconEdit      = (p) => <Icon {...p} d={<><path d="M4 20h4l10-10-4-4L4 16z"/><path d="M14 6l4 4"/></>} />;
const IconTrash     = (p) => <Icon {...p} d={<><path d="M4 7h16"/><path d="M10 11v6M14 11v6"/><path d="M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12"/><path d="M9 7V4h6v3"/></>} />;
const IconEye       = (p) => <Icon {...p} d={<><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></>} />;
const IconFlag      = (p) => <Icon {...p} d={<><path d="M5 21V4"/><path d="M5 4h11l-2 4 2 4H5"/></>} />;
const IconRefresh   = (p) => <Icon {...p} d={<><path d="M21 12a9 9 0 1 1-3-6.7"/><path d="M21 4v5h-5"/></>} />;
const IconSparkles  = (p) => <Icon {...p} d={<><path d="M12 3l1.7 4.3L18 9l-4.3 1.7L12 15l-1.7-4.3L6 9l4.3-1.7z"/><path d="M19 14l1 2.5 2.5 1-2.5 1L19 21l-1-2.5-2.5-1 2.5-1z"/></>} />;
const IconShield    = (p) => <Icon {...p} d={<path d="M12 3l8 3v5c0 4.5-3.5 8.5-8 10-4.5-1.5-8-5.5-8-10V6z"/>} />;
const IconHistory   = (p) => <Icon {...p} d={<><path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/><path d="M12 8v5l3 2"/></>} />;
const IconClose     = (p) => <Icon {...p} d={<><path d="M6 6l12 12"/><path d="M18 6L6 18"/></>} />;
const IconUser      = (p) => <Icon {...p} d={<><circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 4-7 8-7s8 3 8 7"/></>} />;
const IconBuilding  = (p) => <Icon {...p} d={<><rect x="4" y="3" width="16" height="18" rx="1"/><path d="M8 7h2M8 11h2M8 15h2M14 7h2M14 11h2M14 15h2"/></>} />;
const IconZap       = (p) => <Icon {...p} d={<path d="M13 3L4 14h7l-1 7 9-11h-7z"/>} />;
const IconLayout    = (p) => <Icon {...p} d={<><rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18"/><path d="M9 21V9"/></>} />;
const IconColumns   = (p) => <Icon {...p} d={<><rect x="3" y="3" width="18" height="18" rx="2"/><path d="M12 3v18"/></>} />;

Object.assign(window, {
  IconDashboard, IconUpload, IconDatabase, IconCertificate,
  IconSettings, IconSearch, IconBell, IconFile, IconCheck,
  IconAlert, IconClock, IconTruck, IconCoin, IconUp, IconDown,
  IconChevR, IconChevL, IconChevD, IconPlus, IconMore, IconFilter,
  IconDownload, IconExport, IconCopy, IconEdit, IconTrash, IconEye,
  IconFlag, IconRefresh, IconSparkles, IconShield, IconHistory,
  IconClose, IconUser, IconBuilding, IconZap, IconLayout, IconColumns,
});
