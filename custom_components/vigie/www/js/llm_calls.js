// ---- LLM calls: prompt, images, answer
// The Monitoring card loads by itself when the tab shows: one vigie/llm_calls call, no image. A call's images
// are signed and fetched only when its row is opened (60 calls of a few frames each would be hundreds of
// requests). The "calls of this event" dialog opens every row it shows, so it fetches them straight away.
const KINDS = { person: "person check", check: "alarm check", garden: "garden watch" };
function callsHtml(res) {
  const calls = [...res.calls].reverse();
  if (!calls.length) return "<span class='muted small'>no call kept</span>";
  return calls.map((c) => {
    const ok = !c.error && c.answer;
    const a = c.answer || {};
    const res1 = c.error ? `<span style="color:var(--bad)">${esc(c.error)}</span>`
      : ok ? `${a.human_detected ? "<b style='color:var(--bad)'>human</b>" : "nobody"}${a.human_confidence != null ? ` ${(a.human_confidence * 100).toFixed(0)} %` : ""}${a.burglary_signs ? " · <b style='color:var(--bad)'>burglary signs</b>" : ""}`
      : "<span class='muted'>running…</span>";
    const n = (c.images || []).length;
    return `<details class="call" data-imgs="${esc(JSON.stringify(c.images || []))}"><summary>${when(c.t)} · ${esc(KINDS[c.kind] || c.kind)}${c.room ? " · " + esc(roomName(c.room)) : ""} · ${esc(c.model)}`
      + ` · ${c.duration != null ? c.duration + " s" : "…"} · ${res1}</summary>
      <div class="small muted">${n} image(s), in this order:</div><div class="imgs">${n ? "<span class='muted small'>loading…</span>" : ""}</div>
      <div class="small muted">Prompt</div><pre>${esc(res.prompts[c.prompt] || "(prompt no longer kept)")}</pre>
      <div class="small muted">Answer${c.usage ? ` · ${c.usage.in} tokens in, ${c.usage.out + (c.usage.thoughts || 0)} out` : ""}</div>
      <pre>${esc(c.answer ? JSON.stringify(c.answer, null, 2) : c.error || "—")}</pre></details>`;
  }).join("");
}
// A row's images, signed and drawn the first time it opens.
async function callImages(d) {
  if (!d.open || d.dataset.loaded) return;
  d.dataset.loaded = "1";
  const box = d.querySelector(".imgs");
  try {
    const urls = await Promise.all(JSON.parse(d.dataset.imgs || "[]").map(mediaUrl));
    box.innerHTML = urls.map((u, i) => `<img src="${esc(u)}" alt="image ${i + 1}" data-cap="Image ${i + 1}" onerror="this.alt='image ${i + 1}: deleted'">`).join("");
  } catch (e) { delete d.dataset.loaded; box.innerHTML = `<span class="err">${esc(e.message || e)}</span>`; }
}
// toggle doesn't bubble: listen in the capture phase, once per container.
for (const id of ["calls", "calls-dlg-body"]) $(id).addEventListener("toggle", (ev) => { if (ev.target.matches?.("details.call")) callImages(ev.target); }, true);
// Called by showTab, which first runs at boot before this file's let/const exist: nothing here but $ and ws
// until the await (the "loading" flag lives on the element for that reason).
async function loadCalls() {
  const box = $("calls");
  if (box.dataset.loading) return;
  box.dataset.loading = "1";
  try { box.innerHTML = callsHtml(await ws({ type: "vigie/llm_calls", limit: 60 })); }
  catch (e) { box.innerHTML = `<span class="err">${esc(e.message || e)}</span>`; }
  finally { delete box.dataset.loading; }
}
async function showCalls(ids) {
  $("calls-dlg-title").textContent = `LLM: ${ids.length} call${ids.length === 1 ? "" : "s"} of this event`;
  $("calls-dlg-body").innerHTML = "<span class='muted small'>loading…</span>";
  $("calls-dlg").showModal();
  try {
    $("calls-dlg-body").innerHTML = callsHtml(await ws({ type: "vigie/llm_calls", ids }));
    $("calls-dlg-body").querySelectorAll("details").forEach((d) => { d.open = true; callImages(d); });
  } catch (e) { $("calls-dlg-body").innerHTML = `<span class="err">${esc(e.message || e)}</span>`; }
}

$("calls-load").onclick = loadCalls;
$("calls-dlg-close").onclick = () => $("calls-dlg").close();
$("calls-dlg").addEventListener("click", (ev) => { if (ev.target === $("calls-dlg")) $("calls-dlg").close(); });

