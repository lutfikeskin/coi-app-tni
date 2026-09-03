// Wave 2 split of app.js: pure move, no logic changes. Load order in
// web/templates/shell/base.html (all `defer`, document order) is the contract:
// form-serialize -> upload -> combobox -> dirty-leave -> pdf-viewer -> app.
(() => {
  // Searchable comboboxes (Create COI policy + holder pickers). The popup lists
  // server-rendered option controls; this only toggles visibility, filters
  // locally when data-combobox-filter is set, and adds keyboard navigation.
  const comboboxFor = (element) => element?.closest?.('[data-combobox]') || null;

  const setComboboxOpen = (combobox, open) => {
    const input = combobox.querySelector('[data-combobox-input]');
    combobox.classList.toggle('is-open', open);
    if (input) input.setAttribute('aria-expanded', open ? 'true' : 'false');
  };

  const filterComboboxOptions = (combobox) => {
    if (!combobox.hasAttribute('data-combobox-filter')) return;
    const input = combobox.querySelector('[data-combobox-input]');
    const needle = (input?.value || '').trim().toLowerCase();
    let visible = 0;
    combobox.querySelectorAll('[data-combobox-option-item]').forEach((item) => {
      const match = !needle || item.textContent.toLowerCase().includes(needle);
      item.hidden = !match;
      if (match) visible += 1;
    });
    const empty = combobox.querySelector('[data-combobox-empty]');
    if (empty) empty.hidden = visible > 0;
  };

  const comboboxOptionButtons = (combobox) =>
    [...combobox.querySelectorAll('.coi-combobox-option')].filter(
      (button) => !button.closest('[data-combobox-option-item]')?.hidden && !button.disabled,
    );

  const submitComboboxOption = (button) => {
    const form = button?.form || button?.closest?.('form');
    if (form) form.requestSubmit(button);
  };

  document.body.addEventListener('focusin', (event) => {
    const combobox = comboboxFor(event.target);
    document.querySelectorAll('[data-combobox].is-open').forEach((open) => {
      if (open !== combobox) setComboboxOpen(open, false);
    });
    if (combobox && event.target.hasAttribute('data-combobox-input')) {
      filterComboboxOptions(combobox);
      setComboboxOpen(combobox, true);
    }
  });

  document.body.addEventListener('click', (event) => {
    const combobox = comboboxFor(event.target);
    document.querySelectorAll('[data-combobox].is-open').forEach((open) => {
      if (open !== combobox) setComboboxOpen(open, false);
    });
    if (combobox && event.target.closest('[data-combobox-input]')) {
      setComboboxOpen(combobox, true);
    }
  });

  document.body.addEventListener('input', (event) => {
    const combobox = comboboxFor(event.target);
    if (!combobox || !event.target.hasAttribute?.('data-combobox-input')) return;
    filterComboboxOptions(combobox);
    setComboboxOpen(combobox, true);
  });

  document.body.addEventListener('keydown', (event) => {
    const combobox = comboboxFor(event.target);
    if (!combobox) return;
    if (event.key === 'Escape') {
      setComboboxOpen(combobox, false);
      return;
    }
    const options = comboboxOptionButtons(combobox);
    if (!options.length) return;
    const currentIndex = options.indexOf(document.activeElement);
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setComboboxOpen(combobox, true);
      options[Math.min(currentIndex + 1, options.length - 1)].focus();
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      if (currentIndex <= 0) {
        combobox.querySelector('[data-combobox-input]')?.focus();
      } else {
        options[currentIndex - 1].focus();
      }
    } else if (event.key === 'Enter' && event.target.hasAttribute?.('data-combobox-input')) {
      event.preventDefault();
      submitComboboxOption(options[0]);
    }
  });
})();
