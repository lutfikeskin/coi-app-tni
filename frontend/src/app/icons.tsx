import type { ReactNode, SVGProps } from "react";

export type IconName =
  | "audit-log"
  | "bitrix-premiums"
  | "create-coi"
  | "dashboard"
  | "database"
  | "menu"
  | "process-policies"
  | "search"
  | "settings"
  | "telemetry"
  | "user"
  | "x";

type IconProps = SVGProps<SVGSVGElement> & {
  name: IconName;
};

export function Icon({ name, ...props }: IconProps) {
  const paths: Record<IconName, ReactNode> = {
    "audit-log": (
      <>
        <path d="M6 3.75h12v16.5H6z" />
        <path d="M9 8h6M9 12h6M9 16h4" />
      </>
    ),
    "bitrix-premiums": (
      <>
        <path d="M4 7.5h16v11.75H4zM7 7.5V5h10v2.5" />
        <path d="M8 12h8M12 9.5v5" />
      </>
    ),
    "create-coi": (
      <>
        <path d="M5 3.75h10l4 4v12.5H5z" />
        <path d="M15 3.75v4h4M8 13h8M12 9v8" />
      </>
    ),
    dashboard: (
      <>
        <rect x="4" y="4" width="6" height="6" rx="1" />
        <rect x="14" y="4" width="6" height="6" rx="1" />
        <rect x="4" y="14" width="6" height="6" rx="1" />
        <rect x="14" y="14" width="6" height="6" rx="1" />
      </>
    ),
    database: (
      <>
        <ellipse cx="12" cy="5.5" rx="7" ry="3" />
        <path d="M5 5.5v6c0 1.66 3.13 3 7 3s7-1.34 7-3v-6M5 11.5v6c0 1.66 3.13 3 7 3s7-1.34 7-3v-6" />
      </>
    ),
    menu: <path d="M4 7h16M4 12h16M4 17h16" />,
    "process-policies": (
      <>
        <path d="M12 16V4M7.5 8.5 12 4l4.5 4.5" />
        <path d="M5 14v5.5h14V14" />
      </>
    ),
    search: (
      <>
        <circle cx="10.5" cy="10.5" r="6.5" />
        <path d="m15.25 15.25 4.5 4.5" />
      </>
    ),
    settings: (
      <>
        <circle cx="12" cy="12" r="3" />
        <path d="M19.4 15a1.7 1.7 0 0 0 .34 1.88l.06.06-2.86 2.86-.06-.06A1.7 1.7 0 0 0 15 19.4a1.7 1.7 0 0 0-1 .6 1.7 1.7 0 0 0-.4 1.1V21H9.55v-.1A1.7 1.7 0 0 0 8.2 19.3a1.7 1.7 0 0 0-1.88.34l-.06.06-2.86-2.86.06-.06A1.7 1.7 0 0 0 3.8 15a1.7 1.7 0 0 0-.6-1 1.7 1.7 0 0 0-1.1-.4H2V9.55h.1A1.7 1.7 0 0 0 3.7 8.2a1.7 1.7 0 0 0-.34-1.88l-.06-.06L6.16 3.4l.06.06A1.7 1.7 0 0 0 8.1 3.8a1.7 1.7 0 0 0 1-.6 1.7 1.7 0 0 0 .4-1.1V2h4.05v.1a1.7 1.7 0 0 0 1.35 1.6 1.7 1.7 0 0 0 1.88-.34l.06-.06 2.86 2.86-.06.06A1.7 1.7 0 0 0 19.3 8.1c.14.4.36.75.68 1 .3.26.7.4 1.1.4H21v4.05h-.1A1.7 1.7 0 0 0 19.4 15Z" />
      </>
    ),
    telemetry: (
      <>
        <path d="M4 19.5h16M6.5 16V11M12 16V5M17.5 16V8" />
      </>
    ),
    user: (
      <>
        <circle cx="12" cy="8" r="4" />
        <path d="M4.5 20c.75-4 3.25-6 7.5-6s6.75 2 7.5 6" />
      </>
    ),
    x: <path d="m6 6 12 12M18 6 6 18" />,
  };

  return (
    <svg
      aria-hidden="true"
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth="1.75"
      {...props}
    >
      {paths[name]}
    </svg>
  );
}
