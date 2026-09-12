// Wave 2 split of app.js + Wave 3 APG combobox semantics. Load order in
// web/templates/shell/base.html (all `defer`, document order) is the contract:
// form-serialize -> upload -> combobox -> dirty-leave -> pdf-viewer -> app.
(() => {
  // Searchable comboboxes (Create COI policy + holder pickers). The popup lists
  // server-rendered option controls; this only toggles visibility, filters
  // locally when data-combobox-filter is set, and adds keyboard navigation.
  //
  // Wave 3: APG combobox pattern — DOM focus stays in the text input while
  // Arrow keys move a virtual active option exposed via aria-activedescendant.
  // (Previously focus jumped into the option buttons, which broke typing flow
  // and screen-reader context on every keystroke.)
  let comboboxUid = 0;
  const comboboxFor = (element) => element?.closest?.('[data-combobox]') || null;

  const setComboboxOpen = (combobox, open) => {
    const input = combobox.querySelector('[data-combobox-input]');
    combobox.classList.toggle('is-open', open);
    if (input) input.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (!open) {
      delete combobox.dataset.activeIndex;
      if (input) input.removeAttribute('aria-activedescendant');
    }
  };

  const visibleOptions = (combobox) =>
    [...combobox.querySelectorAll('.coi-combobox-option')].filter(
      (button) => !button.closest('[data-combobox-option-item]')?.hidden && !button.disabled,
    );

  const ensureOptionIds = (combobox, options) => {
    if (!combobox.dataset.comboboxUid) {
      comboboxUid += 1;
      combobox.dataset.comboboxUid = String(comboboxUid);
    }
    options.forEach((button, index) => {
      if (!button.id) button.id = `coi-combobox-${combobox.dataset.comboboxUid}-opt-${index}`;
    });
  };

  const activeOptionIndex = (combobox) => {
    const raw = Number(combobox.dataset.activeIndex);
    return Number.isFinite(raw) ? raw : -1;
  };

  const setActiveOption = (combobox, index) => {
    const input = combobox.querySelector('[data-combobox-input]');
    const options = visibleOptions(combobox);
    if (!options.length || !input) {
      delete combobox.dataset.activeIndex;
      if (input) input.removeAttribute('aria-activedescendant');
      return null;
    }
    const clamped = Math.max(0, Math.min(index, options.length - 1));
    ensureOptionIds(combobox, options);
    const active = options[clamped];
    combobox.dataset.activeIndex = String(clamped);
    input.setAttribute('aria-activedescendant', active.id);
    active.scrollIntoView({ block: 'nearest' });
    return active;
  };

  const resetActiveOption = (combobox) => {
    setActiveOption(combobox, 0);
    if (!visibleOptions(combobox).length) {
      const input = combobox.querySelector('[data-combobox-input]');
      delete combobox.dataset.activeIndex;
      if (input) input.removeAttribute('aria-activedescendant');
    }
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
    resetActiveOption(combobox);
  };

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
      if (activeOptionIndex(combobox) < 0) resetActiveOption(combobox);
    }
  });

  document.body.addEventListener('click', (event) => {
    const combobox = comboboxFor(event.target);
    document.querySelectorAll('[data-combobox].is-open').forEach((open) => {
      if (open !== combobox) setComboboxOpen(open, false);
    });
    if (combobox && event.target.closest('[data-combobox-input]')) {
      setComboboxOpen(combobox, true);
      if (activeOptionIndex(combobox) < 0) resetActiveOption(combobox);
    }
  });

  document.body.addEventListener('input', (event) => {
    const combobox = comboboxFor(event.target);
    if (!combobox || !event.target.hasAttribute?.('data-combobox-input')) return;
    filterComboboxOptions(combobox);
    setComboboxOpen(combobox, true);
    resetActiveOption(combobox);
  });

  // Server-rendered results replace the option list; re-anchor the virtual
  // cursor so Enter/Arrows keep working against the fresh nodes.
  document.addEventListener('htmx:after:swap', (event) => {
    const target = document.getElementById(event.detail.ctx.target?.id) || event.detail.ctx.target;
    const list = target?.closest?.('[data-combobox-list]') || target?.querySelector?.('[data-combobox-list]');
    const combobox = list ? comboboxFor(list) : null;
    if (!combobox || !combobox.classList.contains('is-open')) return;
    resetActiveOption(combobox);
  });

  document.body.addEventListener('keydown', (event) => {
    const combobox = comboboxFor(event.target);
    if (!combobox) return;
    if (event.key === 'Escape') {
      setComboboxOpen(combobox, false);
      return;
    }
    const options = visibleOptions(combobox);
    if (!options.length) return;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setComboboxOpen(combobox, true);
      setActiveOption(combobox, activeOptionIndex(combobox) + 1);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setComboboxOpen(combobox, true);
      setActiveOption(combobox, activeOptionIndex(combobox) <= 0 ? 0 : activeOptionIndex(combobox) - 1);
    } else if (event.key === 'Enter' && event.target.hasAttribute?.('data-combobox-input')) {
      event.preventDefault();
      const current = activeOptionIndex(combobox);
      submitComboboxOption(options[current >= 0 ? current : 0]);
    }
  });
})();
