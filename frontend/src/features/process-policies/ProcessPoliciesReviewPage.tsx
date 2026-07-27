import { useEffect, useRef } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { useQuery } from "@tanstack/react-query";

import { ApiError, getProcessPoliciesReview } from "../../api/client";
import { redirectToSignIn } from "../../app/auth";
import { RouteState } from "../../app/RouteState";
import { ReviewWorkbench } from "./ReviewWorkbench";

export function ProcessPoliciesReviewPage() {
  const { jobUuid = "" } = useParams();
  const [searchParams] = useSearchParams();
  const confidence = searchParams.get("confidence") || "";
  const navigate = useNavigate();
  const redirected = useRef(false);

  const reviewQuery = useQuery({
    queryKey: ["process-policies", "review", jobUuid, confidence],
    queryFn: ({ signal }) => getProcessPoliciesReview(jobUuid, confidence, signal),
    enabled: Boolean(jobUuid),
  });

  const authenticationError =
    reviewQuery.error instanceof ApiError && reviewQuery.error.status === 401
      ? reviewQuery.error
      : undefined;
  const forbiddenError =
    reviewQuery.error instanceof ApiError && reviewQuery.error.status === 403
      ? reviewQuery.error
      : undefined;
  const notFoundError =
    reviewQuery.error instanceof ApiError && reviewQuery.error.status === 404
      ? reviewQuery.error
      : undefined;

  useEffect(() => {
    if (!redirected.current && authenticationError) {
      redirected.current = true;
      redirectToSignIn();
    }
  }, [authenticationError]);

  if (authenticationError) {
    return <RouteState title="Your session has ended." message="Sign in again to reopen this review." reference={authenticationError.correlationId} />;
  }
  if (forbiddenError) {
    return <RouteState title="You cannot open this review." message="Your account does not have policy write access." reference={forbiddenError.correlationId} />;
  }
  if (notFoundError) {
    return <RouteState title="Review not found." message="Return to Process Policies and choose another job." action={{ label: "Back to queue", onClick: () => void navigate("/policies/process") }} />;
  }

  const data = reviewQuery.data?.data;

  return (
    <div className="pp-page pp-review-page">
      <nav className="pp-breadcrumb" aria-label="Breadcrumb">
        <Link to="/policies/process">Process Policies</Link>
        <span>/</span>
        <Link to={`/policies/process/jobs/${jobUuid}`}>Job</Link>
        <span>/</span>
        <span>Review</span>
      </nav>

      {reviewQuery.isPending ? <div className="pp-skeleton" aria-hidden="true"><span /><span /><span /></div> : null}
      {reviewQuery.isError ? (
        <section className="pp-section-error" aria-live="polite">
          <p>The review could not be loaded.</p>
          <button type="button" className="secondary-action" onClick={() => void reviewQuery.refetch()}>Retry</button>
        </section>
      ) : null}

      {data ? <ReviewWorkbench key={jobUuid} jobUuid={jobUuid} initial={data} /> : null}
    </div>
  );
}
