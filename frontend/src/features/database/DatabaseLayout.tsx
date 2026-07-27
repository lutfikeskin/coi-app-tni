import type { ReactNode } from "react";
import { NavLink } from "react-router";

export function DatabaseLayout({ children }: { children: ReactNode }) {
  return <div className="database-page">
    <div className="database-breadcrumb"><a href="/app">Workspace</a><span aria-hidden="true">›</span><span>Database</span></div>
    <header className="database-header">
      <div><h1>Policy database</h1><p>Search and inspect policy and customer records without changing portfolio data.</p></div>
    </header>
    <nav className="database-tabs" aria-label="Database sections">
      <NavLink to="/database/policies">Policies</NavLink>
      <NavLink to="/database/customers">Customers</NavLink>
      <NavLink to="/database/reports">Reports</NavLink>
    </nav>
    {children}
  </div>;
}
