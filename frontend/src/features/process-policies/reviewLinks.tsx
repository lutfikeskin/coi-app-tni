import type { ReactNode } from "react";
import { Link } from "react-router";

/** Prefer SPA navigation for /app review hrefs; keep plain anchors for Jinja fallback. */
export function ProcessPoliciesHref({
  href,
  className,
  children,
}: {
  href: string;
  className?: string;
  children: ReactNode;
}) {
  if (href.startsWith("/app/")) {
    return (
      <Link className={className} to={href.slice("/app".length)}>
        {children}
      </Link>
    );
  }
  return (
    <a className={className} href={href}>
      {children}
    </a>
  );
}
