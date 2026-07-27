import { Icon } from "./icons";

type RouteStateProps = {
  title: string;
  message: string;
  reference?: string;
  action?: {
    label: string;
    onClick: () => void;
  };
};

export function RouteState({ title, message, reference, action }: RouteStateProps) {
  return (
    <main id="main-content" className="route-state" tabIndex={-1}>
      <div className="route-state-mark" aria-hidden="true">
        <Icon name="dashboard" />
      </div>
      <h1>{title}</h1>
      <p>{message}</p>
      {reference ? <p className="route-reference">Reference {reference}</p> : null}
      {action ? (
        <button type="button" onClick={action.onClick}>{action.label}</button>
      ) : null}
      <a href="/">Return to sign in</a>
    </main>
  );
}
