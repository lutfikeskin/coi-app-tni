import type { ProcessPoliciesReviewCollectionEditor } from "../../api/client";
import { ROW_ID_KEY, rowKey } from "../../lib/rowIds";
import type { CollectionKind, CollectionRow } from "./reviewWorkbenchState";
import { emptyCollectionTemplate } from "./reviewWorkbenchState";

type Props = {
  kind: CollectionKind;
  title: string;
  rows: CollectionRow[];
  editor: ProcessPoliciesReviewCollectionEditor | null | undefined;
  busy: boolean;
  onChange: (kind: CollectionKind, index: number, field: string, value: string) => void;
  onAdd: (kind: CollectionKind, template: CollectionRow) => void;
  onRemove: (kind: CollectionKind, index: number) => void;
};

export function ReviewCollectionSection({
  kind,
  title,
  rows,
  editor,
  busy,
  onChange,
  onAdd,
  onRemove,
}: Props) {
  if (!editor) return null;
  const fields = Object.keys(rows[0] || editor.rows?.[0]?.values || {}).filter((field) => field !== ROW_ID_KEY);
  return (
    <section className="pp-review-section" aria-label={title}>
      <div className="pp-section-heading">
        <h3>{title}</h3>
        {editor.blocked_reason ? <p className="pp-warning">{editor.blocked_reason}</p> : null}
        {editor.collection_error ? <p className="pp-field-error">{editor.collection_error}</p> : null}
      </div>
      {rows.map((row, index) => (
        <div className="pp-collection-row" key={rowKey(row, `${kind}-${index}`)}>
          <div className="pp-collection-grid">
            {fields.map((field) => (
              <label className="pp-field" key={field}>
                {field.replaceAll("_", " ")}
                <input
                  value={row[field] || ""}
                  disabled={!editor.enabled || busy}
                  onChange={(event) => onChange(kind, index, field, event.target.value)}
                />
              </label>
            ))}
          </div>
          {editor.enabled ? (
            <button type="button" className="secondary-action" disabled={busy} onClick={() => onRemove(kind, index)}>
              Remove row
            </button>
          ) : null}
        </div>
      ))}
      {editor.enabled ? (
        <button
          type="button"
          className="secondary-action"
          disabled={busy}
          onClick={() => onAdd(kind, emptyCollectionTemplate(fields))}
        >
          Add {title.toLowerCase().replace(/s$/, "")}
        </button>
      ) : null}
    </section>
  );
}
