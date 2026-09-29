// Database record pages. Policy detail sections read by default, and one
// section is edited at a time; the customer page filters its policy rows.
//
// The server renders each section's read view or editor; this file only
//  - makes other sections' Edit links inert while one section is open
//    (every save advances the policy version, so two open editors conflict),
//  - counts changes against the stored values and marks changed fields,
//  - asks before Cancel discards changes, and keeps a rejected draft (422/409)
//    guarded by the leave-page warning,
//  - moves focus into an opened editor and back to Edit after it closes.
(() => {
  const ROW_SELECTOR = '[data-vehicle-row], [data-driver-row], [data-coverage-row], [data-interest-row]';
  const FIELD_SELECTOR = 'input:not([type="hidden"]), select, textarea';

  const openSection = () => document.querySelector('[data-policy-section][data-editing]');

  const syncEditLocks = () => {
    const editing = openSection();
    document.querySelectorAll('[data-section-edit]').forEach((link) => {
      const locked = Boolean(editing) && !editing.contains(link);
      link.inert = locked;
      link.toggleAttribute('aria-disabled', locked);
      link.title = locked ? 'Save or cancel the section you are editing first.' : '';
    });
  };

  const fieldChanged = (field) => {
    if ('original' in field.dataset) return field.value !== field.dataset.original;
    if (field instanceof HTMLSelectElement) {
      return [...field.options].some((option) => option.selected !== option.defaultSelected);
    }
    if (field.type === 'checkbox' || field.type === 'radio') return field.checked !== field.defaultChecked;
    return field.value !== field.defaultValue;
  };

  const countChanges = (form) => {
    let count = 0;
    const rows = [...form.querySelectorAll(ROW_SELECTOR)];
    if (!rows.length && !('originalRows' in form.dataset)) {
      // Scalar editor (Policy details).
      form.querySelectorAll(FIELD_SELECTOR).forEach((field) => {
        const changed = fieldChanged(field);
        field.classList.toggle('is-changed', changed);
        if (changed) count += 1;
      });
      return count;
    }
    let kept = 0;
    rows.forEach((row) => {
      if (!('rowOriginal' in row.dataset)) {
        row.classList.add('is-new');
        count += 1;
        return;
      }
      kept += 1;
      row.querySelectorAll(FIELD_SELECTOR).forEach((field) => {
        const changed = fieldChanged(field);
        field.classList.toggle('is-changed', changed);
        if (changed) count += 1;
      });
    });
    return count + Math.max(0, Number(form.dataset.originalRows || 0) - kept);
  };

  const refreshCount = (form) => {
    const label = form.querySelector('[data-section-changes]');
    const count = countChanges(form);
    const draft = form.hasAttribute('data-section-draft');
    form.dataset.changeCount = String(count);
    if (!label) return;
    if (draft) label.textContent = 'Unsaved changes';
    else if (count === 0) label.textContent = 'No changes';
    else label.textContent = `${count} ${count === 1 ? 'change' : 'changes'}`;
    label.classList.toggle('has-changes', draft || count > 0);
  };

  const initForm = (form) => {
    if (form.dataset.sectionReady) return;
    form.dataset.sectionReady = '1';
    const rows = form.querySelectorAll(ROW_SELECTOR);
    const collection = form.querySelector('[data-vehicle-rows], [data-driver-rows], [data-coverage-rows], [data-interest-rows]');
    if (collection) {
      rows.forEach((row) => { row.dataset.rowOriginal = ''; });
      form.dataset.originalRows = String(rows.length);
    }
    // A rejected save re-renders the person's draft; it is not stored yet, so
    // leaving the page must still warn.
    if (form.hasAttribute('data-section-draft')) window.TNIDirtyLeave?.markSaved(form, '\u0000draft');
    refreshCount(form);
  };

  const initAll = () => {
    document.querySelectorAll('form[data-section-form]').forEach(initForm);
    syncEditLocks();
  };

  const focusSection = (section) => {
    if (!section?.matches('[data-policy-section]')) return;
    if (section.hasAttribute('data-editing')) {
      const target = section.querySelector('[aria-invalid="true"]')
        || section.querySelector('.policy-field-input, .review-field-input, [data-add-vehicle], [data-add-driver], [data-add-coverage], [data-add-interest]');
      target?.focus({ preventScroll: false });
      return;
    }
    (section.querySelector('[data-section-edit]') || section.querySelector('h2'))?.focus({ preventScroll: true });
  };

  document.addEventListener('input', (event) => {
    const form = event.target.closest?.('form[data-section-form]');
    if (form) refreshCount(form);
  });
  document.addEventListener('change', (event) => {
    const form = event.target.closest?.('form[data-section-form]');
    if (form) refreshCount(form);
  });
  // Adding or removing a collection row changes the count without an input
  // event. Capture phase: app.js removes the row while the click bubbles, and
  // the form must be found while the button is still inside it.
  document.addEventListener('click', (event) => {
    const form = event.target.closest?.('form[data-section-form]');
    if (!form || !event.target.closest('[data-add-vehicle], [data-add-driver], [data-add-coverage], [data-add-interest], [data-remove-vehicle], [data-remove-driver], [data-remove-coverage], [data-remove-interest]')) return;
    setTimeout(() => refreshCount(form));
  }, true);

  // Capture phase: runs before HTMX sees the click, so a declined prompt stops the request.
  document.addEventListener('click', (event) => {
    const cancel = event.target.closest?.('[data-section-cancel]');
    const form = cancel?.closest('form[data-section-form]');
    if (!form) return;
    const count = Number(form.dataset.changeCount || 0);
    const draft = form.hasAttribute('data-section-draft');
    if (!count && !draft) return;
    const message = draft
      ? 'Discard your unsaved changes?'
      : `Discard ${count} ${count === 1 ? 'change' : 'changes'}?`;
    if (!window.confirm(message)) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }, true);

  // Customer page: All / Active filter over already-rendered rows. Without
  // JavaScript every row stays visible.
  document.addEventListener('click', (event) => {
    const button = event.target.closest?.('[data-row-filter]');
    if (!button) return;
    const rows = document.getElementById(button.getAttribute('aria-controls'));
    if (!rows) return;
    const activeOnly = button.dataset.rowFilter === 'active';
    button.parentElement.querySelectorAll('[data-row-filter]').forEach((other) => {
      other.setAttribute('aria-pressed', String(other === button));
    });
    rows.querySelectorAll('[data-row-active]').forEach((row) => {
      row.hidden = activeOnly && row.dataset.rowActive !== 'true';
    });
  });

  document.addEventListener('htmx:after:swap', (event) => {
    initAll();
    const id = event.detail?.ctx?.target?.id;
    if (id) focusSection(document.getElementById(id));
  });

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initAll);
  else initAll();
})();
