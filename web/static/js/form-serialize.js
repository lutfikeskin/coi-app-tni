/* Shared form serialization for dirty tracking.
   Loaded before app.js and review-draft-autosave.js. Classic script (no
   modules) so CSP `script-src 'self'` and load order are unchanged.
   Exposes window.TNIFormSerialize = { REVIEW_SAVE_ONLY_FIELDS, serializeForm }. */
(function () {
  'use strict';

  // Controls that are only meaningful at save time; toggling them must not
  // mark a review dirty or trigger draft autosave.
  var REVIEW_SAVE_ONLY_FIELDS = ['confirm_existing_update', 'reviewed_diff_token'];

  var SKIPPED_NAMES = {
    _csrf: true,
    idempotency_key: true,
    expected_draft_version: true,
    expected_state_token: true,
    version: true,
  };

  function isSaveOnly(name) {
    return REVIEW_SAVE_ONLY_FIELDS.indexOf(name) !== -1;
  }

  // Canonical snapshot of a form's dirty-relevant state. Unlike FormData-only
  // serialization, unchecked checkboxes/radios are represented explicitly so
  // unchecking a box is detected as a change. Output is sorted and encoded
  // so comparison is order- and escaping-stable.
  function serializeForm(form) {
    if (!(form instanceof HTMLFormElement)) return '';
    var parts = [];
    var elements = form.elements;
    for (var i = 0; i < elements.length; i++) {
      var el = elements[i];
      if (!el || !el.name || el.disabled) continue;
      if (SKIPPED_NAMES[el.name] || isSaveOnly(el.name)) continue;
      // Ignore newly cloned, still-empty collection rows until the user types
      // into them so adding a row does not trigger a spurious autosave morph.
      if (typeof el.closest === 'function' && el.closest('[data-new-row]')) continue;
      var tag = (el.tagName || '').toUpperCase();
      var type = (el.type || '').toLowerCase();
      if (tag === 'INPUT' && (type === 'checkbox' || type === 'radio')) {
        parts.push(
          encodeURIComponent(el.name) + '=' + (el.checked ? encodeURIComponent(el.value) : '!unchecked')
        );
      } else if (tag === 'SELECT' && el.multiple) {
        for (var o = 0; o < el.options.length; o++) {
          if (el.options[o].selected) {
            parts.push(encodeURIComponent(el.name) + '=' + encodeURIComponent(el.options[o].value));
          }
        }
      } else if (tag === 'INPUT' && type === 'file') {
        // File inputs: compare selected file names/sizes (not contents).
        var files = el.files || [];
        for (var f = 0; f < files.length; f++) {
          parts.push(
            encodeURIComponent(el.name) + '=file:' + encodeURIComponent(files[f].name) + ':' + files[f].size
          );
        }
      } else if ('value' in el) {
        parts.push(encodeURIComponent(el.name) + '=' + encodeURIComponent(el.value));
      }
    }
    parts.sort();
    return parts.join('&');
  }

  window.TNIFormSerialize = {
    REVIEW_SAVE_ONLY_FIELDS: REVIEW_SAVE_ONLY_FIELDS,
    serializeForm: serializeForm,
  };
})();
