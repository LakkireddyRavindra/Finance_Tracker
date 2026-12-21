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
const menu = document.querySelector('details');
document.addEventListener('click', event => {
  if (menu && !menu.contains(event.target)) menu.open = false;
});
document.addEventListener('keydown', event => {
  if (menu && event.key === 'Escape') menu.open = false;
});
