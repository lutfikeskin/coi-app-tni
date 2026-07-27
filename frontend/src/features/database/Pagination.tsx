import { Link } from "react-router";

export function Pagination({ page, totalPages, totalItems, parameters }: {
  page: number;
  totalPages: number;
  totalItems: number;
  parameters: URLSearchParams;
}) {
  function href(nextPage: number) {
    const next = new URLSearchParams(parameters);
    if (nextPage === 1) next.delete("page"); else next.set("page", String(nextPage));
    return `?${next.toString()}`;
  }
  return <nav className="database-pagination" aria-label="Results pages">
    <p>{totalItems.toLocaleString()} {totalItems === 1 ? "record" : "records"}</p>
    <div>
      {page > 1 ? <Link to={href(page - 1)} rel="prev">Previous</Link> : <span aria-disabled="true">Previous</span>}
      <span>Page {page} of {Math.max(totalPages, 1)}</span>
      {page < totalPages ? <Link to={href(page + 1)} rel="next">Next</Link> : <span aria-disabled="true">Next</span>}
    </div>
  </nav>;
}
