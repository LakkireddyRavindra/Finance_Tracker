document.querySelector('[data-theme-switch]')?.addEventListener('click', () => {
  const root = document.documentElement;
  root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
  try { localStorage.theme = root.dataset.theme; } catch {}
});
document.querySelectorAll('[data-confirm]').forEach(form => {
  form.addEventListener('submit', event => {
    if (!confirm(form.dataset.confirm)) event.preventDefault();
  });
});
document.querySelectorAll('[data-period]').forEach(select => {
  select.addEventListener('change', () => select.form.requestSubmit());
});
const menu = document.querySelector('header details');
document.addEventListener('click', event => {
  if (menu && !menu.contains(event.target)) menu.open = false;
});
document.addEventListener('keydown', event => {
  if (menu && event.key === 'Escape') menu.open = false;
});

// Keep the form submitted by the browser in sync with the visible choices.
document.querySelectorAll('.smart').forEach(form => {
  function show(name, visible) {
    const field = form.querySelector('[data-field="' + name + '"]');
    if (!field) return;
    field.hidden = !visible;
    field.querySelectorAll('input,select,textarea').forEach(el => el.disabled = !visible);
  }
  function refresh() {
    const kind = form.elements.namedItem('kind')?.value;
    const category = form.elements.namedItem('category')?.value;
    const tracked = form.elements.namedItem('tracked')?.checked;
    show('weight', category === 'gold');
    show('cash_value', ['life', 'linked'].includes(kind));
    show('linked_asset', kind === 'borrowed');
    show('account', tracked);
    show('funding', tracked && kind !== 'borrowed');
  }
  form.addEventListener('change', refresh);
  refresh();
});
