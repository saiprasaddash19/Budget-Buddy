// Runs before the first paint, so the page never flashes the wrong theme. A file rather than a script in
// index.html, because the Content-Security-Policy (middleware.py, vercel.json) allows no inline scripts.
document.documentElement.dataset.theme = (() => { try { return localStorage.getItem('rs:theme') } catch (e) {} })() || (matchMedia('(prefers-color-scheme:dark)').matches ? 'dark' : 'light');
