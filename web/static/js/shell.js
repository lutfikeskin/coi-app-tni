(() => {
  const toggle = document.querySelector('.nav-toggle');
  const closeButton = document.querySelector('.nav-close');
  const rail = document.querySelector('.rail');
  const scrim = document.querySelector('.nav-scrim');
  if (!toggle || !closeButton || !rail || !scrim) return;

  let previousFocus = null;
  const focusableSelector = 'a[href], button:not([disabled]), summary, input:not([disabled])';

  const close = () => {
    document.body.classList.remove('nav-open');
    toggle.setAttribute('aria-expanded', 'false');
    rail.removeAttribute('role');
    rail.removeAttribute('aria-modal');
    if (previousFocus) previousFocus.focus();
  };

  const open = () => {
    previousFocus = document.activeElement;
    document.body.classList.add('nav-open');
    toggle.setAttribute('aria-expanded', 'true');
    rail.setAttribute('role', 'dialog');
    rail.setAttribute('aria-modal', 'true');
    closeButton.focus();
  };

  toggle.addEventListener('click', open);
  closeButton.addEventListener('click', close);
  scrim.addEventListener('click', close);
  rail.querySelectorAll('a').forEach((link) => link.addEventListener('click', close));
  document.addEventListener('keydown', (event) => {
    if (!document.body.classList.contains('nav-open')) return;
    if (event.key === 'Escape') { event.preventDefault(); close(); return; }
    if (event.key !== 'Tab') return;
    const focusable = [...rail.querySelectorAll(focusableSelector)].filter((element) => !element.hidden);
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
})();
