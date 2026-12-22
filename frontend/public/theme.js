// Dark unless this browser chose otherwise (src/lib/theme.tsx), before the first paint.
// A file of its own: the production server runs no inline scripts.
try {
  const theme = localStorage.getItem('hubnisio.theme');
  if (
    theme === 'light' ||
    (theme === 'system' && !matchMedia('(prefers-color-scheme: dark)').matches)
  ) {
    document.documentElement.classList.remove('dark');
  }
} catch {}
