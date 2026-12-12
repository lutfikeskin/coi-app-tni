// Searchable comboboxes (Create COI policy + holder, Cancellation, and No-Loss pickers).
// Implements the WAI-ARIA APG combobox pattern: DOM focus stays in the text input while
// Arrow keys move a highlighted active option exposed via aria-activedescendant and
// data-highlighted="true". Options stay out of the Tab order (single tab stop).
(() => {
  let comboboxUid = 0;
  const comboboxFor = (element) => element?.closest?.('[data-combobox]') || null;

  const syncAriaControls = (combobox) => {
    const input = combobox.querySelector('[data-combobox-input]');
    if (!input) return;
    const listbox = combobox.querySelector('[role="listbox"]');
    if (listbox) {
      if (!listbox.id) {
        if (!combobox.dataset.comboboxUid) {
          comboboxUid += 1;
          combobox.dataset.comboboxUid = String(comboboxUid);
        }
        listbox.id = `coi-combobox-${combobox.dataset.comboboxUid}-listbox`;
      }
      input.setAttribute('aria-controls', listbox.id);
    }
  };

  const clearHighlights = (combobox) => {
    combobox.querySelectorAll('.coi-combobox-option[data-highlighted]').forEach((option) => {
      option.removeAttribute('data-highlighted');
    });
  };

  const setComboboxOpen = (combobox, open) => {
    const input = combobox.querySelector('[data-combobox-input]');
    syncAriaControls(combobox);
    combobox.classList.toggle('is-open', open);
    if (input) input.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (!open) {
      delete combobox.dataset.activeIndex;
      clearHighlights(combobox);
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

  const setActiveOption = (combobox, index, { scroll = true } = {}) => {
    const input = combobox.querySelector('[data-combobox-input]');
    const options = visibleOptions(combobox);
    clearHighlights(combobox);
    if (!options.length || !input) {
      delete combobox.dataset.activeIndex;
      if (input) input.removeAttribute('aria-activedescendant');
      return null;
    }
    const clamped = Math.max(0, Math.min(index, options.length - 1));
    ensureOptionIds(combobox, options);
    const active = options[clamped];
    combobox.dataset.activeIndex = String(clamped);
    active.setAttribute('data-highlighted', 'true');
    input.setAttribute('aria-activedescendant', active.id);
    if (scroll) active.scrollIntoView({ block: 'nearest' });
    return active;
  };

  const resetActiveOption = (combobox) => {
    setActiveOption(combobox, 0, { scroll: false });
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

  const initAllComboboxes = () => {
    document.querySelectorAll('[data-combobox]').forEach(syncAriaControls);
  };

  initAllComboboxes();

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

  // Keep DOM focus in the combobox input when pressing an option so blur doesn't collapse the popup.
  document.body.addEventListener('pointerdown', (event) => {
    const option = event.target?.closest?.('.coi-combobox-option');
    if (option && comboboxFor(option)) event.preventDefault();
  });

  // Keep pointer hover and keyboard virtual cursor synchronized.
  document.body.addEventListener('pointermove', (event) => {
    const option = event.target?.closest?.('.coi-combobox-option');
    if (!option || option.disabled) return;
    const combobox = comboboxFor(option);
    if (!combobox || !combobox.classList.contains('is-open')) return;
    const options = visibleOptions(combobox);
    const index = options.indexOf(option);
    if (index !== -1 && index !== activeOptionIndex(combobox)) {
      setActiveOption(combobox, index, { scroll: false });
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

  // Server-rendered results replace the option list; re-anchor aria-controls and the virtual cursor.
  document.addEventListener('htmx:after:swap', (event) => {
    initAllComboboxes();
    const target = document.getElementById(event.detail.ctx.target?.id) || event.detail.ctx.target;
    const list = target?.closest?.('[data-combobox-list]') || target?.querySelector?.('[data-combobox-list]');
    const combobox = list ? comboboxFor(list) : null;
    if (!combobox || !combobox.classList.contains('is-open')) return;
    syncAriaControls(combobox);
    resetActiveOption(combobox);
  });

  document.body.addEventListener('keydown', (event) => {
    const combobox = comboboxFor(event.target);
    if (!combobox) return;
    if (event.key === 'Escape') {
      if (combobox.classList.contains('is-open')) {
        event.preventDefault();
        event.stopPropagation();
        setComboboxOpen(combobox, false);
        combobox.querySelector('[data-combobox-input]')?.focus();
      }
      return;
    }
    const options = visibleOptions(combobox);
    if (event.key === 'Enter' && event.target.hasAttribute?.('data-combobox-input')) {
      if (event.isComposing) return;
      event.preventDefault();
      if (!options.length) return;
      const current = activeOptionIndex(combobox);
      submitComboboxOption(options[current >= 0 ? current : 0]);
      return;
    }
    if (!options.length) return;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      const wasOpen = combobox.classList.contains('is-open');
      setComboboxOpen(combobox, true);
      const next = !wasOpen || activeOptionIndex(combobox) < 0 ? 0 : activeOptionIndex(combobox) + 1;
      setActiveOption(combobox, next);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      const wasOpen = combobox.classList.contains('is-open');
      setComboboxOpen(combobox, true);
      const current = activeOptionIndex(combobox);
      const next = !wasOpen || current < 0 ? options.length - 1 : Math.max(0, current - 1);
      setActiveOption(combobox, next);
    }
  });
})();
