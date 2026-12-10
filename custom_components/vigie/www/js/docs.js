// ---- "?": README.md rendered (marked + mermaid, loaded from the CDN the first time; offline: the raw text)
// Pinned with their hashes: this page holds the frontend's admin connection, so a CDN file changed
// behind our back must not run (sha384 of these exact versions; a new version needs a new hash).
const LIBS = {
  marked: { src: "https://cdn.jsdelivr.net/npm/marked@12.0.2/marked.min.js",
            sri: "sha384-/TQbtLCAerC3jgaim+N78RZSDYV7ryeoBCVqTuzRrFec2akfBkHS7ACQ3PQhvMVi" },
  mermaid: { src: "https://cdn.jsdelivr.net/npm/mermaid@10.9.1/dist/mermaid.min.js",
             sri: "sha384-WmdflGW9aGfoBdHc4rRyWzYuAjEmDwMdGdiPNacbwfGKxBW/SO6guzuQ76qjnSlr" },
};
const loadScript = (lib) => new Promise((ok, ko) => {
  const el = document.createElement("script");
  el.src = lib.src; el.integrity = lib.sri; el.crossOrigin = "anonymous"; el.onload = ok; el.onerror = ko;
  document.head.append(el);
});
const REPO = "https://github.com/ThomasRobertFr/vigie";
const REPO_RAW = "https://raw.githubusercontent.com/ThomasRobertFr/vigie";
const slug = (t) => t.trim().toLowerCase().replace(/[^\p{L}\p{N}\s-]/gu, "").replace(/\s/g, "-");  // GitHub's heading anchors
let helpDone = false;
async function openHelp() {
  $("help-dlg").showModal();
  if (helpDone) return;
  const body = $("help-body");
  body.innerHTML = `<span class="muted small">Loading…</span>`;
  let md;
  try { md = (await ws({ type: "vigie/doc" })).markdown; }
  catch (e) {
    body.innerHTML = `<span class="err">${esc(e.code === "unknown_command" ? "Available after the next Home Assistant restart (new vigie/doc command)." : e.message || e)}</span>`;
    return;
  }
  try {
    if (!window.marked) await loadScript(LIBS.marked);
    body.innerHTML = window.marked.parse(md);
  } catch (_) {
    body.innerHTML = `<div class="muted small">Formatting unavailable (offline?): the raw text.</div><pre>${esc(md)}</pre>`;
    helpDone = true; return;
  }
  body.querySelectorAll("h1, h2, h3, h4").forEach((h) => { h.id = slug(h.textContent); });
  body.querySelectorAll("a[href]").forEach((a) => {
    const href = a.getAttribute("href");
    if (href.startsWith("#")) return;  // in-page: handled below
    if (!/^https?:/.test(href)) a.href = new URL(href, `${REPO}/blob/main/custom_components/vigie/`).href;
    a.target = "_blank"; a.rel = "noopener";
  });
  // relative images (the README's screenshots) are on GitHub, not served by Home Assistant
  body.querySelectorAll("img[src]").forEach((img) => {
    const src = img.getAttribute("src");
    if (!/^(https?:|data:)/.test(src)) img.src = new URL(src, `${REPO_RAW}/main/custom_components/vigie/`).href;
  });
  const blocks = [...body.querySelectorAll("pre > code.language-mermaid")];
  if (blocks.length) {
    try {
      if (!window.mermaid) await loadScript(LIBS.mermaid);
      const bg = getComputedStyle(document.documentElement).getPropertyValue("--panel").trim();
      const dark = (() => { const c = document.createElement("canvas").getContext("2d"); c.fillStyle = bg || "#fff"; c.fillRect(0, 0, 1, 1);
        const [r, g, b] = c.getImageData(0, 0, 1, 1).data; return r * .3 + g * .59 + b * .11 < 128; })();
      window.mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: dark ? "dark" : "default", fontFamily: "inherit",
        // at most their natural size; only a diagram wider than the pop-up is scaled down to its width
        flowchart: { useMaxWidth: true }, state: { useMaxWidth: true }, sequence: { useMaxWidth: true } });
      const nodes = blocks.map((code) => { const d = document.createElement("div"); d.className = "mermaid"; d.textContent = code.textContent; code.parentElement.replaceWith(d); return d; });
      // a diagram drawn while hidden comes out at size 0: open the collapsed "How it works" blocks while drawing
      const closed = [...body.querySelectorAll("details:not([open])")];
      closed.forEach((d) => { d.open = true; });
      try { await window.mermaid.run({ nodes }); } finally { closed.forEach((d) => { d.open = false; }); }
    } catch (e) { console.warn("mermaid", e); }
  }
  helpDone = true;
}
$("h-help").onclick = openHelp;
$("help-close").onclick = () => $("help-dlg").close();
$("help-dlg").addEventListener("click", (ev) => {
  if (ev.target === $("help-dlg")) return $("help-dlg").close();  // backdrop
  const a = ev.target.closest('a[href^="#"]');
  if (a) { ev.preventDefault(); $("help-body").querySelector(`[id="${CSS.escape(decodeURIComponent(a.getAttribute("href").slice(1)))}"]`)?.scrollIntoView({ behavior: "smooth", block: "start" }); }
});

