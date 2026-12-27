/* In-app assistant panel.
 *
 * The panel lives outside #main-content, so boosted navigation keeps it open.
 * The server owns identity, authorization, answers and links: this script only
 * sends text plus a page hint, renders server events, and renders HTML that the
 * server already escaped (answers use a server-side Markdown subset).
 */
(() => {
  if (window.__tniAgent) return;
  window.__tniAgent = true;

  const $ = (id) => document.getElementById(id);
  const panel = $('agent-panel');
  const launcher = $('agent-launcher');
  if (!panel || !launcher) return;

  const log = $('agent-log');
  const empty = $('agent-empty');
  const input = $('agent-input');
  const composer = $('agent-composer');
  const sendButton = $('agent-send');
  const stopButton = $('agent-stop');
  const activity = $('agent-activity');
  const notice = $('agent-notice');
  const errorNotice = $('agent-error');
  const historyNav = $('agent-history');
  const historyToggle = $('agent-history-toggle');
  const sessionList = $('agent-session-list');
  const sessionTitle = $('agent-session-title');
  const renameForm = $('agent-rename-form');
  const renameInput = $('agent-rename-input');
  const contextChip = $('agent-context');
  const contextText = $('agent-context-text');
  const expandButton = $('agent-expand');

  const STORE_KEY = 'tni-agent';
  const MESSAGES = {
    'agent.busy': 'A reply is already running. Wait for it or press Stop.',
    'agent.rate_limit': 'Too many messages in a minute. Wait a moment.',
    'agent.daily_limit': "The assistant's daily limit was reached.",
    'agent.user_daily_limit': 'You reached your daily assistant limit. It resets at midnight Eastern time.',
    'agent.stale_version': 'The conversation changed in another tab. It was reloaded.',
    'agent.disabled': 'The assistant is turned off.',
    'agent.access_revoked': 'Your access to the assistant ended. Sign in again.',
    'agent.deadline': 'The reply took too long and was stopped. Try a narrower question.',
    'agent.budget_exceeded': 'That needed more lookup steps than one answer allows; try asking for fewer items at a time.',
    'agent.output_truncated': 'The reply reached the length limit before it could finish. Try asking for fewer items at a time.',
    'agent.provider_unavailable': 'The AI service is unavailable right now. Try again shortly.',
    'agent.provider_timeout': 'The AI service did not answer in time. Try again.',
    'agent.provider_refusal': 'The AI service declined to answer this request.',
    'agent.provider_unconfigured': 'The AI service is not configured.',
    'agent.history_incompatible': 'This conversation is from an older version. Start a new one.',
    'agent.history_withheld': 'This conversation refers to records you can no longer open. Start a new one.',
    'agent.config_changed': 'The assistant was updated. Start a new conversation.',
    'agent.interrupted': 'The reply was interrupted.',
    'agent.empty_answer': 'The assistant returned no answer. Try rephrasing.',
    'agent.persistence_uncertain': 'The reply may not have been saved. Reload the conversation.',
    'agent.provider_busy': 'The AI service is busy. Wait a moment and try again.',
    'agent.model_no_answer': 'The AI model returned no usable answer. Try rephrasing.',
    'agent.invalid_tool_calls': 'The assistant could not form a valid request. Try a more specific question.',
  };

  const state = {
    sessionId: null,
    version: 1,
    runId: null,
    controller: null,
    pageContext: null,
    useContext: true,
    busy: false,
  };

  // ---------- helpers ----------
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || '';
  const newKey = () => {
    const bytes = new Uint8Array(18);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  };
  const remember = (patch) => {
    try {
      const current = JSON.parse(localStorage.getItem(STORE_KEY) || '{}');
      localStorage.setItem(STORE_KEY, JSON.stringify({ ...current, ...patch }));
    } catch (_) { /* storage is optional */ }
  };
  const recall = () => {
    try { return JSON.parse(localStorage.getItem(STORE_KEY) || '{}'); } catch (_) { return {}; }
  };
  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const ICON_PATHS = {
    edit: ['M12 20h9', 'M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z'],
    trash: ['M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6'],
    'thumb-up': ['M7 11v9H4a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1zm0 0 3.2-6.5A1.5 1.5 0 0 1 13 5.2V9h5.6a2 2 0 0 1 2 2.3l-1.1 7A2 2 0 0 1 17.5 20H7'],
    'thumb-down': ['M17 13V4h3a1 1 0 0 1 1 1v7a1 1 0 0 1-1 1zm0 0-3.2 6.5A1.5 1.5 0 0 1 11 18.8V15H5.4a2 2 0 0 1-2-2.3l1.1-7A2 2 0 0 1 6.5 4H17'],
  };
  const iconSvg = (name) => {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('class', 'nav-icon-svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    for (const d of ICON_PATHS[name] || []) {
      const path = document.createElementNS(SVG_NS, 'path');
      path.setAttribute('d', d);
      svg.appendChild(path);
    }
    return svg;
  };
  const friendly = (code, fallback) => MESSAGES[code] || fallback || 'Something went wrong. Try again.';

  async function api(method, url, body) {
    const headers = { Accept: 'application/json' };
    if (method !== 'GET') {
      headers['Content-Type'] = 'application/json';
      headers['X-CSRF-Token'] = csrf();
    }
    const response = await fetch(url, {
      method,
      headers,
      credentials: 'same-origin',
      body: method === 'GET' ? undefined : JSON.stringify(body || {}),
    });
    if (response.status === 204) return null;
    let payload = null;
    try { payload = await response.json(); } catch (_) { payload = null; }
    if (!response.ok) {
      const error = new Error(payload?.message || 'Request failed.');
      error.code = payload?.error_code;
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  function showNotice(text, isError = false) {
    if (!text) {
      notice.hidden = true;
      notice.textContent = '';
      if (errorNotice) { errorNotice.hidden = true; errorNotice.textContent = ''; }
      return;
    }
    if (isError && errorNotice) {
      notice.hidden = true;
      notice.textContent = '';
      errorNotice.textContent = text;
      errorNotice.hidden = false;
      return;
    }
    if (errorNotice) { errorNotice.hidden = true; errorNotice.textContent = ''; }
    notice.textContent = text;
    notice.classList.toggle('is-error', isError);
    notice.hidden = false;
  }

  function scrollDown() { log.scrollTop = log.scrollHeight; }

  // ---------- page context ----------
  function detectPage() {
    const match = window.location.pathname.match(/^\/database\/(policies|customers)\/(\d+)(?:\/|$)/);
    if (!match) return null;
    return { resource_type: match[1] === 'policies' ? 'policy' : 'customer', resource_id: Number(match[2]) };
  }

  const hintsBox = $('agent-hints');
  const hintCache = new Map();

  async function refreshHints() {
    const page = state.useContext ? state.pageContext : null;
    hintsBox.replaceChildren();
    hintsBox.hidden = true;
    if (!page || panel.hidden) return;
    const key = `${page.resource_type}/${page.resource_id}`;
    let hints = hintCache.get(key);
    if (!hints) {
      try {
        hints = (await api('GET', `/agent/hints/${key}`)).hints || [];
      } catch (_) {
        hints = [];
      }
      hintCache.set(key, hints);
    }
    // The page may have changed while loading.
    const now = state.useContext ? state.pageContext : null;
    if (!now || `${now.resource_type}/${now.resource_id}` !== key) return;
    for (const hint of hints) {
      const chip = el('button', 'agent-hint', hint.text);
      chip.type = 'button';
      chip.title = hint.question;
      chip.addEventListener('click', () => {
        input.value = hint.question;
        input.focus();
      });
      hintsBox.appendChild(chip);
    }
    hintsBox.hidden = hints.length === 0;
  }

  function refreshContext() {
    const page = detectPage();
    const changed = JSON.stringify(page) !== JSON.stringify(state.pageContext);
    state.pageContext = page;
    if (changed) state.useContext = true;
    const show = Boolean(page && state.useContext);
    contextChip.hidden = !show;
    if (show) contextText.textContent = `This ${page.resource_type} (#${page.resource_id})`;
    for (const button of document.querySelectorAll('.agent-suggestion[data-page]')) {
      button.hidden = !page || button.dataset.page !== page.resource_type;
    }
    refreshHints();
  }

  // ---------- rendering ----------
  function renderSources(container, sources) {
    if (!sources || !sources.length) return;
    const wrap = el('div', 'agent-sources');
    for (const source of sources) {
      if (source.available === false) {
        const badge = el('span', 'agent-source is-unavailable', `${source.label} (unavailable)`);
        badge.title = 'This link is no longer available.';
        wrap.appendChild(badge);
        continue;
      }
      // Internal paths only: resolve against the page origin to reject protocol-relative,
      // backslash-host (/\evil.com) and scheme URLs, then assign the validated absolute href.
      if (
        typeof source.href !== 'string'
        || !source.href.startsWith('/')
        || source.href.startsWith('//')
        || source.href.startsWith('/\\')
      ) continue;
      let resolved;
      try {
        resolved = new URL(source.href, location.origin);
      } catch (_) {
        continue;
      }
      if (resolved.origin !== location.origin) continue;
      const link = el('a', 'agent-source', source.label);
      link.href = resolved.href;
      // Plain navigation: a boosted request would try to swap a PDF or an
      // external redirect into the page.
      link.setAttribute('hx-boost', 'false');
      if (source.new_tab) {
        link.target = '_blank';
        link.rel = 'noopener';
        link.title = 'Opens in a new tab';
      }
      wrap.appendChild(link);
    }
    if (wrap.childElementCount) container.appendChild(wrap);
  }

  function renderAction(container, action, { waitForRun = false } = {}) {
    const card = el('div', 'agent-action');
    card.dataset.actionId = action.id;
    const summary = action.summary || {};
    card.appendChild(el('h3', '', summary.title || 'Confirm this action'));
    const fields = summary.fields || [];
    if (fields.length) {
      const list = el('dl');
      for (const field of fields) {
        list.appendChild(el('dt', '', field.label));
        const classes = [field.long ? 'agent-action-long' : '', field.highlight ? 'is-custom' : ''];
        list.appendChild(el('dd', classes.filter(Boolean).join(' '), field.value ?? '—'));
      }
      card.appendChild(list);
    }
    if (summary.note) card.appendChild(el('p', 'agent-action-status', summary.note));
    if (action.status === 'pending') {
      const row = el('div', 'agent-row');
      const confirm = el('button', 'primary-button', summary.confirm_label || 'Confirm');
      confirm.type = 'button';
      // One key per card: a double click repeats the same request instead of conflicting.
      const key = newKey();
      if (waitForRun) {
        // The reply that proposed this is still running; enable once it ends.
        confirm.disabled = true;
        confirm.dataset.awaitRun = 'true';
      }
      confirm.addEventListener('click', () => confirmAction(action.id, card, confirm, key));
      row.appendChild(confirm);
      card.appendChild(row);
      scheduleExpiry(card, row, action.expires_at);
    } else {
      card.classList.add('is-settled');
      const labels = {
        executed: 'Done.',
        failed: 'This action failed.',
        expired: 'This proposal expired. Ask again to prepare it.',
        cancelled: 'Replaced by a newer proposal.',
        executing: 'Working…',
      };
      card.appendChild(el('p', 'agent-action-status', labels[action.status] || action.status));
      if (action.status === 'expired') card.appendChild(prepareAgainButton());
    }
    container.appendChild(card);
  }

  // A new card cancels earlier pending ones about the same thing; settle them now
  // rather than when their button is pressed.
  function markReplaced(ids) {
    for (const id of ids || []) {
      const card = log.querySelector(`.agent-action[data-action-id="${CSS.escape(id)}"]`);
      if (!card || card.classList.contains('is-settled')) continue;
      const row = card.querySelector('.agent-row');
      const hadFocus = row && row.contains(document.activeElement);
      row?.remove();
      card.classList.add('is-settled');
      card.appendChild(el('p', 'agent-action-status', 'Replaced by a newer proposal.'));
      if (hadFocus) input.focus({ preventScroll: true });
    }
  }

  function expirePendingCards(turn) {
    for (const card of turn.querySelectorAll('.agent-action:not(.is-settled)')) {
      card.querySelector('.agent-row')?.remove();
      card.classList.add('is-settled');
      card.appendChild(el('p', 'agent-action-status', 'This proposal expired. Ask again to prepare it.'));
      card.appendChild(prepareAgainButton());
    }
  }

  function prepareAgainButton() {
    const button = el('button', 'secondary-button', 'Prepare again');
    button.type = 'button';
    button.addEventListener('click', () => {
      input.value = 'Please prepare that again with current details.';
      input.focus();
    });
    return button;
  }

  function scheduleExpiry(card, row, expiresAt) {
    if (!expiresAt) return;
    // Server times are UTC without a zone suffix.
    const text = /[zZ]|[+-]\d\d:?\d\d$/.test(expiresAt) ? expiresAt : `${expiresAt}Z`;
    const delay = Date.parse(text) - Date.now();
    if (Number.isNaN(delay)) return;
    window.setTimeout(() => {
      if (!row.isConnected || card.classList.contains('is-settled')) return;
      const hadFocus = row.contains(document.activeElement);
      row.remove();
      card.classList.add('is-settled');
      card.appendChild(el('p', 'agent-action-status', 'This proposal expired.'));
      const retryBtn = prepareAgainButton();
      card.appendChild(retryBtn);
      if (hadFocus) retryBtn.focus({ preventScroll: true });
    }, Math.max(0, delay));
  }

  function renderFeedback(container, runId, current, answerNode) {
    const row = el('div', 'agent-feedback');
    if (answerNode && navigator.clipboard) {
      const copy = el('button', 'agent-feedback-button', 'Copy');
      copy.type = 'button';
      copy.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(answerNode.innerText);
          copy.textContent = 'Copied';
          showNotice('Answer copied to clipboard.');
        } catch (_) {
          copy.textContent = 'Copy failed';
          showNotice('Could not copy answer to clipboard.', true);
        }
      });
      row.appendChild(copy);
    }
    const sessionId = state.sessionId;
    const submitFeedback = async (rating, comment = null) => {
      try {
        await api('POST', `/agent/sessions/${sessionId}/runs/${runId}/feedback`, { rating, comment });
        for (const button of row.querySelectorAll('button[data-rating]')) {
          button.setAttribute('aria-pressed', String(button.dataset.rating === rating));
        }
        showNotice('Feedback saved.');
      } catch (error) {
        showNotice(friendly(error.code, error.message), true);
      }
    };
    const openDownFeedbackForm = (downButton) => {
      const existing = container.querySelector('.agent-feedback-form');
      if (existing) {
        existing.remove();
        downButton.focus();
        return;
      }
      const form = el('form', 'agent-feedback-form');
      form.setAttribute('hx-boost', 'false');
      const fieldId = `agent-fb-${runId}`;
      const label = el('label', '', 'What was wrong? (optional, seen by assistant admins)');
      label.htmlFor = fieldId;
      const textarea = el('textarea', '');
      textarea.id = fieldId;
      textarea.rows = 2;
      textarea.maxLength = 500;
      const actions = el('div', 'agent-row');
      const saveBtn = el('button', 'primary-button', 'Submit feedback');
      saveBtn.type = 'submit';
      const cancelBtn = el('button', 'secondary-button', 'Cancel');
      cancelBtn.type = 'button';
      const dismiss = () => {
        form.remove();
        downButton.focus();
      };
      cancelBtn.addEventListener('click', dismiss);
      form.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          dismiss();
        }
      });
      form.addEventListener('submit', async (event) => {
        event.preventDefault();
        const comment = textarea.value.trim() || null;
        form.remove();
        await submitFeedback('down', comment);
        downButton.focus();
      });
      actions.append(saveBtn, cancelBtn);
      form.append(label, textarea, actions);
      container.appendChild(form);
      textarea.focus();
      scrollDown();
    };
    for (const [rating, iconName, label] of [['up', 'thumb-up', 'Helpful'], ['down', 'thumb-down', 'Not helpful']]) {
      const button = el('button', 'agent-feedback-button');
      button.type = 'button';
      button.dataset.rating = rating;
      button.setAttribute('aria-label', label);
      button.setAttribute('aria-pressed', String(current === rating));
      button.appendChild(iconSvg(iconName));
      button.addEventListener('click', () => {
        if (rating === 'down') openDownFeedbackForm(button);
        else {
          container.querySelector('.agent-feedback-form')?.remove();
          submitFeedback('up', null);
        }
      });
      row.appendChild(button);
    }
    container.appendChild(row);
  }

  function renderAssistantHtml(node, html) {
    // The server escapes all text and emits only a fixed Markdown subset.
    node.classList.remove('is-streaming');
    node.innerHTML = html;
  }

  function newTurn(userText) {
    empty.hidden = true;
    const turn = el('div', 'agent-turn');
    if (userText) turn.appendChild(el('div', 'agent-message is-user', userText));
    log.appendChild(turn);
    scrollDown();
    return turn;
  }

  function renderConversation(view) {
    log.querySelectorAll('.agent-turn').forEach((node) => node.remove());
    const byRun = new Map();
    for (const run of view.runs || []) byRun.set(run.id, { run, messages: [] });
    for (const message of view.messages || []) byRun.get(message.run_id)?.messages.push(message);
    let any = false;
    for (const { run, messages } of byRun.values()) {
      any = true;
      const turn = newTurn(null);
      if (run.expired) {
        turn.appendChild(el('div', 'agent-message is-notice',
          'This part of the conversation was removed after the retention period.'));
        continue;
      }
      if (run.withheld) {
        turn.appendChild(el('div', 'agent-message is-notice',
          'This part of the conversation is hidden because it refers to records you can no longer open.'));
        continue;
      }
      for (const message of messages) {
        if (message.role === 'user') {
          turn.appendChild(el('div', 'agent-message is-user', message.text));
        } else if (message.role === 'assistant') {
          const node = el('div', 'agent-message is-assistant');
          renderAssistantHtml(node, message.html || '');
          turn.appendChild(node);
        } else {
          turn.appendChild(el('div', 'agent-message is-notice', message.text));
        }
      }
      if (run.status === 'failed' || run.status === 'interrupted') {
        turn.appendChild(el('div', 'agent-error-line', friendly(run.error_code, 'This reply did not finish.')));
      } else if (run.status === 'cancelled') {
        turn.appendChild(el('div', 'agent-error-line', 'Stopped.'));
      }
      for (const action of run.actions || []) renderAction(turn, action);
      renderSources(turn, run.sources);
      if (run.kind === 'message' && run.status === 'completed') {
        const answers = turn.querySelectorAll('.agent-message.is-assistant');
        renderFeedback(turn, run.id, run.feedback, answers[answers.length - 1]);
      }
    }
    empty.hidden = any;
    scrollDown();
  }

  // ---------- sessions ----------
  async function listSessions() {
    const payload = await api('GET', '/agent/sessions');
    sessionList.replaceChildren();
    const sessions = payload.sessions || [];
    if (!sessions.length) {
      sessionList.appendChild(el('li', 'agent-session-empty', 'No conversations yet.'));
    }
    for (const session of sessions) {
      const item = el('li');
      if (session.id === state.sessionId) item.classList.add('is-current');
      const open = el('button', 'agent-session-open');
      open.type = 'button';
      open.append(el('span', 'visually-hidden', 'Open '), document.createTextNode(session.title));
      open.addEventListener('click', () => { openSession(session.id); toggleHistory(false); input.focus(); });
      const rename = el('button', 'agent-icon-button');
      rename.type = 'button';
      rename.setAttribute('aria-label', `Rename ${session.title}`);
      rename.appendChild(iconSvg('edit'));
      rename.addEventListener('click', () => startRename(session));
      const remove = el('button', 'agent-icon-button');
      remove.type = 'button';
      remove.setAttribute('aria-label', `Delete ${session.title}`);
      remove.appendChild(iconSvg('trash'));
      remove.addEventListener('click', () => deleteSession(session));
      item.append(open, rename, remove);
      sessionList.appendChild(item);
    }
  }

  async function openSession(id) {
    try {
      const view = await api('GET', `/agent/sessions/${id}`);
      state.sessionId = view.id;
      state.version = view.version;
      sessionTitle.textContent = view.title;
      remember({ sessionId: view.id });
      showNotice(view.withheld ? 'Some earlier messages are hidden because they refer to records you can no longer open.' : '');
      renderConversation(view);
      const last = (view.runs || [])[view.runs.length - 1];
      if (last && last.status === 'running' && !state.busy) followRun(view.id, last.id);
    } catch (error) {
      if (error.status === 404) {
        remember({ sessionId: null });
        startNew();
      } else {
        showNotice(friendly(error.code, error.message), true);
      }
    }
  }

  // A reply started in another tab (or before a reload) is still running: poll it.
  let following = null;
  async function followRun(sessionId, runId) {
    if (following === runId) return;
    following = runId;
    showNotice('A reply is still being written. It will appear here when it finishes.');
    for (let attempt = 0; attempt < 90 && following === runId; attempt += 1) {
      await new Promise((resolve) => window.setTimeout(resolve, 2000));
      try {
        const run = await api('GET', `/agent/sessions/${sessionId}/runs/${runId}`);
        if (run.status !== 'running') break;
      } catch (_) {
        break;
      }
    }
    if (following === runId && state.sessionId === sessionId) {
      following = null;
      await openSession(sessionId);
    }
  }

  function startNew() {
    following = null;
    state.sessionId = null;
    state.version = 1;
    sessionTitle.textContent = 'New conversation';
    remember({ sessionId: null });
    log.querySelectorAll('.agent-turn').forEach((node) => node.remove());
    empty.hidden = false;
    showNotice('');
    input.focus();
  }

  function startRename(session) {
    renameForm.hidden = false;
    renameForm.dataset.sessionId = session.id;
    renameInput.value = session.title;
    renameInput.focus();
  }

  async function deleteSession(session) {
    const message = `Delete "${session.title}"? This cannot be undone.`;
    const confirmed = window.TNIConfirm
      ? await window.TNIConfirm({
        title: 'Delete conversation?',
        message,
        confirmLabel: 'Delete',
        danger: true,
      })
      : window.confirm(message);
    if (!confirmed) return;
    try {
      await api('DELETE', `/agent/sessions/${session.id}`);
      if (session.id === state.sessionId) startNew();
      await listSessions();
      const firstOpen = sessionList.querySelector('.agent-session-open');
      if (firstOpen instanceof HTMLElement) firstOpen.focus();
      else historyToggle.focus();
    } catch (error) {
      showNotice(friendly(error.code, error.message), true);
    }
  }

  function toggleHistory(force) {
    const show = force ?? historyNav.hidden;
    historyNav.hidden = !show;
    historyToggle.setAttribute('aria-expanded', String(show));
    if (show) listSessions().catch((error) => showNotice(friendly(error.code, error.message), true));
  }

  // ---------- streaming ----------
  function setBusy(busy) {
    const sendHadFocus = busy && document.activeElement === sendButton;
    const stopHadFocus = !busy && document.activeElement === stopButton;
    state.busy = busy;
    sendButton.disabled = busy;
    stopButton.hidden = !busy;
    input.readOnly = busy;
    if (!busy) activity.textContent = '';
    if (sendHadFocus) stopButton.focus({ preventScroll: true });
    else if (stopHadFocus) input.focus({ preventScroll: true });
  }

  async function* readEvents(response) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
      let boundary;
      while ((boundary = buffer.search(/\r?\n\r?\n/)) !== -1) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary).replace(/^\r?\n\r?\n/, '');
        const data = frame
          .split(/\r?\n/)
          .filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).replace(/^ /, ''))
          .join('\n');
        if (data) {
          try { yield JSON.parse(data); } catch (_) { /* ignore malformed frame */ }
        }
      }
      if (done) break;
    }
  }

  async function ensureSession() {
    if (state.sessionId) return;
    const created = await api('POST', '/agent/sessions', {});
    state.sessionId = created.id;
    state.version = created.version;
    remember({ sessionId: created.id });
  }

  async function send(text) {
    if (state.busy || !text.trim()) return;
    showNotice('');
    setBusy(true);
    const turn = newTurn(text);
    const steps = el('div', 'agent-steps');
    const answer = el('div', 'agent-message is-assistant is-streaming');
    turn.append(steps, answer);
    activity.textContent = 'Thinking…';
    const body = {
      message: text,
      expected_version: state.version,
      idempotency_key: newKey(),
      page_context: state.useContext && state.pageContext ? state.pageContext : {},
    };
    let finished = false;
    try {
      await ensureSession();
      body.expected_version = state.version;
      state.controller = new AbortController();
      const response = await fetch(`/agent/sessions/${state.sessionId}/turns`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf(), Accept: 'text/event-stream' },
        credentials: 'same-origin',
        body: JSON.stringify(body),
        signal: state.controller.signal,
      });
      const type = response.headers.get('Content-Type') || '';
      if (!response.ok || !type.includes('text/event-stream')) {
        let payload = null;
        try { payload = await response.json(); } catch (_) { payload = null; }
        if (response.ok && payload?.duplicate) {
          await openSession(state.sessionId);
          finished = true;
          return;
        }
        const error = new Error(payload?.message || 'Request failed.');
        error.code = payload?.error_code;
        throw error;
      }
      let current = null;
      for await (const envelope of readEvents(response)) {
        const data = envelope.data || {};
        switch (envelope.type) {
          case 'run.started':
            state.runId = envelope.run_id;
            if (typeof data.version === 'number') state.version = data.version;
            break;
          case 'assistant.delta':
            activity.textContent = 'Writing…';
            answer.textContent += data.text || '';
            scrollDown();
            break;
          case 'tool.started':
            current = el('span', 'agent-step is-running', data.label || 'Checking');
            steps.appendChild(current);
            activity.textContent = `${data.label || 'Checking'}…`;
            // Text before a tool call is provisional; the final answer replaces it.
            answer.textContent = '';
            break;
          case 'tool.completed':
            if (current) {
              current.classList.remove('is-running');
              if (data.status !== 'completed') current.classList.add('is-failed');
              current = null;
            }
            activity.textContent = 'Thinking…';
            break;
          case 'action.proposed':
            markReplaced(data.action.replaced);
            renderAction(turn, data.action, { waitForRun: true });
            break;
          case 'run.completed':
            finished = true;
            if (typeof data.version === 'number') state.version = data.version;
            renderAssistantHtml(answer, data.html || '');
            renderSources(turn, data.sources);
            if (state.runId) renderFeedback(turn, state.runId, null, answer);
            break;
          case 'run.cancelled':
            finished = true;
            if (!answer.textContent) answer.remove();
            expirePendingCards(turn);
            turn.appendChild(el('div', 'agent-error-line', 'Stopped.'));
            break;
          case 'run.failed':
            finished = true;
            // Text streamed before a refusal is not an answer; it is not saved either.
            if (!answer.textContent || data.code === 'agent.provider_refusal') answer.remove();
            expirePendingCards(turn);
            turn.appendChild(el('div', 'agent-error-line', friendly(data.code)));
            break;
          default:
            break;
        }
        // Keep proposal cards below the answer.
        turn.querySelectorAll('.agent-action').forEach((card) => turn.appendChild(card));
        scrollDown();
      }
      if (!finished) {
        expirePendingCards(turn);
        turn.appendChild(el('div', 'agent-error-line', friendly('agent.interrupted')));
      }
    } catch (error) {
      expirePendingCards(turn);
      if (error.name === 'AbortError') {
        turn.appendChild(el('div', 'agent-error-line', 'Stopped.'));
      } else {
        if (!answer.textContent) answer.remove();
        turn.appendChild(el('div', 'agent-error-line', friendly(error.code, error.message)));
        if (error.code === 'agent.stale_version' && state.sessionId) await openSession(state.sessionId);
      }
    } finally {
      state.controller = null;
      state.runId = null;
      setBusy(false);
      for (const button of log.querySelectorAll('button[data-await-run]')) {
        button.disabled = false;
        delete button.dataset.awaitRun;
      }
      refreshTitle();
    }
  }

  async function refreshTitle() {
    if (!state.sessionId || sessionTitle.textContent !== 'New conversation') return;
    try {
      const view = await api('GET', `/agent/sessions/${state.sessionId}`);
      sessionTitle.textContent = view.title;
      state.version = view.version;
    } catch (_) { /* title is cosmetic */ }
  }

  async function stop() {
    const runId = state.runId;
    if (runId && state.sessionId) {
      try { await api('POST', `/agent/sessions/${state.sessionId}/runs/${runId}/cancel`, {}); } catch (_) { /* best effort */ }
    }
    state.controller?.abort();
  }

  async function confirmAction(actionId, card, button, key) {
    if (state.busy) return;
    button.disabled = true;
    button.textContent = 'Working…';
    try {
      const result = await api('POST', `/agent/sessions/${state.sessionId}/actions/${actionId}/confirm`, {
        idempotency_key: key,
      });
      if (result.duplicate) {
        await openSession(state.sessionId);
        return;
      }
      card.classList.add('is-settled');
      const row = button.parentElement;
      const hadFocus = row && row.contains(document.activeElement);
      row?.remove();
      card.appendChild(el('p', 'agent-action-status',
        result.action_status === 'executed' ? 'Done.' : 'This action failed.'));
      if (hadFocus) input.focus({ preventScroll: true });
      if (typeof result.version === 'number') state.version = result.version;
      const turn = newTurn(null);
      const node = el('div', result.action_status === 'executed' ? 'agent-message is-assistant' : 'agent-message is-notice');
      renderAssistantHtml(node, result.html || '');
      turn.appendChild(node);
      renderSources(turn, result.sources);
    } catch (error) {
      button.disabled = false;
      button.textContent = 'Try again';
      showNotice(friendly(error.code, error.message), true);
      if (error.code && error.code.startsWith('agent.action_')) {
        const row = button.parentElement;
        const hadFocus = row && row.contains(document.activeElement);
        row?.remove();
        card.classList.add('is-settled');
        if (hadFocus) input.focus({ preventScroll: true });
      }
    }
  }

  // ---------- open / close ----------
  function openPanel({ focusInput = true } = {}) {
    panel.hidden = false;
    launcher.setAttribute('aria-expanded', 'true');
    remember({ open: true });
    refreshContext();
    const { sessionId } = recall();
    if (sessionId && !state.sessionId) openSession(sessionId);
    if (focusInput) input.focus();
  }

  function closePanel() {
    panel.hidden = true;
    launcher.setAttribute('aria-expanded', 'false');
    remember({ open: false });
    launcher.focus();
  }

  launcher.addEventListener('click', () => openPanel({ focusInput: true }));
  $('agent-close').addEventListener('click', closePanel);
  $('agent-new').addEventListener('click', () => { if (!state.busy) startNew(); });
  historyToggle.addEventListener('click', () => toggleHistory());
  expandButton.addEventListener('click', () => {
    const wide = !panel.classList.contains('is-wide');
    panel.classList.toggle('is-wide', wide);
    expandButton.setAttribute('aria-pressed', String(wide));
    remember({ wide });
  });
  $('agent-context-clear').addEventListener('click', () => {
    state.useContext = false;
    contextChip.hidden = true;
    refreshHints();
    input.focus();
  });
  $('agent-rename-cancel').addEventListener('click', () => {
    renameForm.hidden = true;
    historyToggle.focus();
  });
  renameForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    const id = renameForm.dataset.sessionId;
    try {
      const updated = await api('POST', `/agent/sessions/${id}/title`, { title: renameInput.value });
      if (id === state.sessionId) {
        sessionTitle.textContent = updated.title;
        state.version = updated.version;
      }
      renameForm.hidden = true;
      await listSessions();
      historyToggle.focus();
    } catch (error) {
      showNotice(friendly(error.code, error.message), true);
    }
  });
  composer.addEventListener('submit', (event) => {
    event.preventDefault();
    const text = input.value;
    if (!text.trim() || state.busy) return;
    input.value = '';
    send(text);
  });
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      composer.requestSubmit();
    }
  });
  stopButton.addEventListener('click', stop);
  for (const button of document.querySelectorAll('.agent-suggestion')) {
    button.addEventListener('click', () => {
      input.value = button.dataset.prefill ?? button.textContent.trim();
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
    });
  }
  panel.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    event.stopPropagation();
    if (!renameForm.hidden) {
      renameForm.hidden = true;
      historyToggle.focus();
      return;
    }
    if (!historyNav.hidden) {
      toggleHistory(false);
      historyToggle.focus();
      return;
    }
    closePanel();
  });
  document.addEventListener('keydown', (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key === '/') {
      event.preventDefault();
      if (panel.hidden) openPanel({ focusInput: true }); else closePanel();
    }
  });
  document.addEventListener('htmx:after:history:push', refreshContext);
  document.addEventListener('htmx:after:swap', refreshContext);
  window.addEventListener('popstate', refreshContext);

  const saved = recall();
  if (saved.wide) {
    panel.classList.add('is-wide');
    expandButton.setAttribute('aria-pressed', 'true');
  }
  refreshContext();
  if (saved.open) openPanel({ focusInput: false });
})();
