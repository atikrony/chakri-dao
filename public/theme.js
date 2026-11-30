/* Runs before the page paints (loaded without defer in <head>), so the saved theme never flashes. */
try {
  const t = localStorage.getItem("cd-theme");
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
} catch {}
