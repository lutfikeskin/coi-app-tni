import type { ProcessPoliciesReviewEditableField } from "../../api/schema.generated";

type Props = {
  fields: ProcessPoliciesReviewEditableField[];
  values: Record<string, string>;
  busy: boolean;
  onChange: (name: string, value: string) => void;
};

export function ReviewPolicyFields({ fields, values, busy, onChange }: Props) {
  return (
    <section className="pp-review-section">
      <div className="pp-section-heading"><h3>Policy fields</h3></div>
      <div className="pp-collection-grid">
        {fields.map((field) => (
          <label className="pp-field" key={field.name}>
            {field.label}
            {field.confidence ? <span className="pp-confidence">{field.confidence}</span> : null}
            <input
              type={field.input_type === "date" ? "date" : "text"}
              value={values[field.name] ?? field.value}
              disabled={busy}
              onChange={(event) => onChange(field.name, event.target.value)}
            />
            {field.error ? <span className="pp-field-error">{field.error}</span> : null}
            {field.evidence_snippet ? <span className="pp-summary">{field.evidence_snippet}</span> : null}
          </label>
        ))}
      </div>
    </section>
  );
}
