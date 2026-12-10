// ---- The period: the camera timelines cover a start and an end, always shown in the period bar (#pbar). By default
// the live preset, the last `panel.timeline_hours` (3 h) (`last`: its start slides with now; the bar's live button); a
// drag, a nudge, a session (journal or bar) make it a chosen period; closing that session, or live, go back to it.
// The header's timeline-clock button pins / unpins the bar to the top.
let PERIOD = { s: 0, e: 0, live: true, sid: null, last: true };  // live: the end follows now; sid: the journal session it still matches
const PV = { a: 0, b: 0 };    // what the period bar shows (its zoom)
const HOUR = 3600, MIN_SPAN = 300;
const nowS = () => Math.floor(Date.now() / 30000) * 30;  // rounded so the markup stays the same between polls
function tlRange() {  // [start, end] of the camera timelines
  const now = nowS();
  if (PERIOD.last) return [now - tlHours() * 3600, now];
  return [PERIOD.s, PERIOD.live ? Math.max(now, PERIOD.s + MIN_SPAN) : PERIOD.e];
}

// ---- The period bar (#pbar): sessions as bands (a click selects one), incidents as stripes, every camera event
// as a tick, the period as a window with two handles (drag them, or the window; ←/→ on a focused handle: 5 min,
// with ⇧: 1 h), a button on each side extends it by 1 h (the end's greyed while live). In a camera's viewer it is that zone's timeline: its events as markers
// instead of the ticks (a click opens one), the capture's gaps hatched and the image shown as a line; a click
// that isn't a drag (on the window, or outside it but not on a session) shows the capture at that moment. The bar shows the period with a margin on each side; that zoom stays
// put while a handle is dragged (else the handle runs away from the pointer) and is re-fitted when it's released.
let pDrag = null, pSnap = { s: false, e: false }, pAnim = 0, pFrame = 0;
// In a camera's viewer the bar shows the period alone, edge to edge (no window, no handles; drag the hour axis to slide
// it); the zoom-out button (24 h around) widens it to edit the period as on the page, the zoom-in one goes back. pWide: widened.
let pWide = false;
const zoomFit = () => !!zoomBarRoom() && !pWide;
function periodDay(t) {  // "Today", "Yesterday", "Thu 27 Nov"
  const k = Math.round((dayStart(Date.now() / 1000) - dayStart(t)) / 86400);
  return k === 0 ? "Today" : k === 1 ? "Yesterday" : sessionDay(t);
}
function periodDayShort(t) {  // phones: "" (today), "Yest.", "Thu 27"
  const k = Math.round((dayStart(Date.now() / 1000) - dayStart(t)) / 86400);
  if (k === 0) return "";
  if (k === 1) return "Yest.";
  const d = new Date(t * 1000);
  return `${d.toLocaleDateString("en-GB", { weekday: "short" })} ${d.getDate()}`;
}
const dayBoth = (t, trailing = " ") => {  // both forms, CSS shows one (.dl wide, .ds phones)
  const sh = periodDayShort(t);
  return `<span class="dl">${esc(periodDay(t))}${trailing}</span><span class="ds">${sh ? esc(sh) + trailing : ""}</span>`;
};
function setPeriod(s, e, o = {}) {
  // o.sid: the journal session it comes from; o.live: the end follows now (default: when e is now);
  // o.refit (default true): re-fit the bar's zoom; o.render (default true): redraw and fetch
  const now = nowS();
  e = Math.min(e, now);
  const live = o.live ?? e >= now - 30;
  s = Math.min(s, e - MIN_SPAN);
  let sid = o.sid ?? null;
  if (o.sid === undefined && selectedSession) {  // still exactly the session opened in the journal?
    const x = (S?.sessions || []).find((y) => y.id === selectedSession);
    if (x && x.started === s && (x.ended == null ? live : !live && x.ended === e)) sid = x.id;
  }
  PERIOD = { s, e, live, sid, last: !!o.last };
  playStop();
  if (o.refit !== false) fitBar();
  if (o.render !== false) { renderCams(); load(); }
}
function lastHours(o = {}) {  // back to the live preset
  const now = nowS();
  setPeriod(now - tlHours() * 3600, now, { live: true, sid: null, last: true, ...o });
}
function marginTarget() {  // the period plus a margin on each side (≥ 30 min, 35 % of the period), never far past now
  const [s, e] = tlRange(), now = nowS(), pad = Math.max(1800, (e - s) * 0.35);
  return { a: s - pad, b: Math.max(Math.min(e + pad, now + Math.max(600, (e - s) * 0.06)), e + 300) };
}
function fitTarget() {  // what the bar shows: the period alone in a camera's viewer (unless widened), else with its margin
  if (!zoomFit()) return marginTarget();
  const [s, e] = tlRange();
  return { a: s, b: e };
}
function fitBar(animate = true) {
  const T = fitTarget(), id = ++pAnim;
  if (!animate || !PV.b) { PV.a = T.a; PV.b = T.b; return; }
  const A = { ...PV }, t0 = performance.now();
  const step = (now) => {
    if (id !== pAnim) return;
    const k = Math.min(1, (now - t0) / 260), f = 1 - Math.pow(1 - k, 3);
    PV.a = A.a + (T.a - A.a) * f; PV.b = A.b + (T.b - A.b) * f;
    drawBar();
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
function periodFetchRange() {  // what the bar may show: the events to fetch (vigie/state since / until)
  const T = marginTarget(), a = Math.min(PV.a || T.a, T.a, PERIOD.s), b = Math.max(PV.b || T.b, T.b);  // the margin's events too (the viewer's arrows)
  return { since: Math.floor(a / 600) * 600, until: PERIOD.live ? null : Math.ceil(b / 600) * 600 + 600 };
}

function renderPeriod() {  // the bar and its live button (with renderCams: every poll, every change)
  updatePbarStuck();
  if (PERIOD.last) { const [s0, e0] = tlRange(); Object.assign(PERIOD, { s: s0, e: e0, live: true }); }
  $("p-live").classList.toggle("on", PERIOD.last);
  const from = PERIOD.sid && (S?.sessions || []).find((x) => x.id === PERIOD.sid);
  if (from && PERIOD.live && from.ended != null) { PERIOD.live = false; PERIOD.e = from.ended; fitBar(); }  // it was disarmed meanwhile
  if (PERIOD.live) PERIOD.e = nowS();
  if (!PV.b) fitBar(false);
  const [s, e] = tlRange(), sameDay = dayStart(s) === dayStart(e);
  $("p-when").innerHTML = `${dayBoth(s)}${hm(s)} → ${PERIOD.live ? `<span class="pill sm info">${ic("broadcast")} now</span>` : `${sameDay ? "" : dayBoth(e)}${hm(e)}`}`;
  $("p-dur").textContent = "· " + dur(e - s);
  const sess = S?.sessions || [];
  const match = PERIOD.sid && sess.find((x) => x.id === PERIOD.sid);
  $("p-match").innerHTML = match ? `<span class="pill sm info">${sessionIcon(match)} ${esc(sessionName(match))} session</span>` : "";
  document.querySelectorAll("#pbar [data-nudge]").forEach((b) => {
    const up = +b.dataset.d > 0, isS = b.dataset.nudge === "s";
    b.disabled = isS ? up && s + HOUR > e - MIN_SPAN : up ? PERIOD.live : e - HOUR < s + MIN_SPAN;
  });
  drawBar();
}
// Pinned (the header's timeline-clock button, once in period mode), the bar sticks under the header; once stuck (the marker just
// above it went under the header), it gets a shadow.
let hdrH = 0, pPinned = false;
function updatePbarStuck() {
  const bar = $("pbar"), tb = $("tl-period");
  bar.classList.toggle("pinned", pPinned);
  tb.classList.toggle("on", pPinned);
  tb.classList.toggle("pinned", pPinned);
  bar.classList.toggle("stuck", pPinned && !!bar.offsetParent && $("pbar-top").getBoundingClientRect().top < hdrH + 4);  // the bar (2 px below the marker) sticks 6 px under the header
}
new ResizeObserver(() => {
  hdrH = document.querySelector("header").offsetHeight;
  document.documentElement.style.setProperty("--hdr-h", `${hdrH}px`);
  updatePbarStuck();
}).observe(document.querySelector("header"));
addEventListener("scroll", updatePbarStuck, { passive: true });

function drawBar() {
  if (!S) return;
  const tr = $("ptrack"), [s, e] = tlRange(), span = PV.b - PV.a, now = nowS();
  const pct = (t) => (t - PV.a) / span * 100, cl = (x) => Math.max(-1, Math.min(101, x)), f = (x) => x.toFixed(2);
  let h = "";
  for (const x of S.sessions || []) {  // sessions
    const a = pct(x.started), b = pct(sessEnd(x));
    if (b < 0 || a > 100) continue;
    const name = sessionName(x), w = cl(b) - cl(a);
    const tone = sessColor(x);
    const tip = `<b>${sessionIcon(x)} ${esc(name)}</b><div>${esc(sessionWhen(x))}</div>`;
    h += `<div class="sb" style="left:${f(cl(a))}%;width:${f(w)}%;--c:${tone}" data-psess="${esc(x.id)}" data-tipid="pb-${esc(x.id)}" data-tip="${esc(tip)}">`
      + `<span class="nm">${sessionIcon(x)} ${w > 9 ? esc(name) : ""}</span></div>`;
  }
  for (let m = dayStart(PV.a) + 86400; m < PV.b; m = dayStart(m + 90000)) h += `<div class="mid" style="left:${f(pct(m))}%"></div>`;
  const visitSessions = (S.sessions || []).filter((x) => x.kind === "visit");
  for (const v of visitsIn(PV.a, PV.b)) {  // visitor mode inside an arm session (older events); a visit's own session shows it
    if (visitSessions.some((x) => Math.abs(x.started - v.t0) < 5)) continue;
    const a = pct(v.t0), b = pct(v.t1);
    h += `<div class="vb" style="left:${f(cl(a))}%;width:${f(Math.max(cl(b) - cl(a), 0.3))}%"></div>`;
  }
  for (const i of incidentsIn(PV.a, PV.b)) {  // incidents
    const a = pct(i.t0), b = pct(i.t1);
    h += `<div class="ib" style="left:${f(cl(a))}%;width:${f(Math.max(cl(b) - cl(a), 0.3))}%;--c:${incColor(i)}"></div>`;
  }
  const zr = zoomBarRoom(), zc = zr && cardOf(zr);  // in a camera's viewer: that zone's timeline
  tr.classList.toggle("zt", !!zc);
  let marks = "";
  if (zc) {
    const sel = Z.evT, capAt = Z.capt ? Z.capt.at : null;
    h += capGaps(zc, PV.a, Math.min(PV.b, now), pct);
    if (capAt != null) h += `<span class="capcur" style="left:${f(pct(capAt))}%"></span>`;
    marks = motionMarks(zc, PV.a, PV.b, pct).replace(/data-tipid="/g, 'data-tipid="z')  // its sensors' key points, under its events, as on the card
      + [...(zc.history || [])].filter((ev) => { const x = pct(ev.t); return x >= -1 && x <= 101; }).sort((p, q) => tlRank(p) - tlRank(q)).map((ev) => {
      const st = evSt(ev), minor = st === "trace" || st === "false_positive" || st === "area";
      return `<span class="zm${minor ? " minor" : ""}${ev.pending ? " pending" : ""}${ev.t === sel ? " sel" : ""}" style="left:${f(pct(ev.t))}%;--c:var(--st-${st})"`
        + ` data-zt="${ev.t}" data-tipid="pz-${ev.t}" data-tip="${esc(tlTip(ev))}"></span>`;
    }).join("");
  } else for (const c of [...S.cameras, ...(S.zones || [])]) for (const ev of c.history || []) {  // every zone's events
    const x = pct(ev.t);
    if (x < 0 || x > 100) continue;
    const st = evSt(ev);
    h += `<span class="ev${st === "trace" || st === "false_positive" ? " minor" : ""}" style="left:${f(x)}%;--c:var(--st-${st})"></span>`;
  }
  const nx = pct(now);
  if (nx < 100) h += `<div class="future" style="left:${f(Math.max(0, nx))}%"></div><div class="nowl" style="left:${f(nx)}%"></div>`;
  const a = pct(s), b = pct(e), fit = zoomFit();  // the period: outside dimmed, a window, two handles (not in the fitted viewer)
  $("pbar").classList.toggle("zfit", fit);
  for (const w of document.querySelectorAll("#pbar .p-wide")) {  // zoom out (24 h around), or in the widened viewer: back to the period alone
    const inn = !!(zr && pWide), t = inn ? "Zoom in: the period only" : "Zoom out: 24 h around";
    if (w.dataset.tip !== t) { w.dataset.tip = t; w.setAttribute("aria-label", t); w.innerHTML = ic(inn ? "magnify-plus-outline" : "magnify-minus-outline"); }
  }
  if (!fit) h += `<div class="dim" style="left:0;width:${f(Math.max(0, cl(a)))}%"></div><div class="dim" style="left:${f(Math.min(100, cl(b)))}%;right:0"></div>`
    + `<div class="win" data-pdrag="m" style="left:${f(cl(a))}%;width:${f(cl(b) - cl(a))}%"></div>`
    + `<div class="h${pSnap.s ? " snap" : ""}${a < 0 ? " off" : ""}" data-pdrag="s" tabindex="0" role="slider" aria-label="start of the period" aria-valuetext="${hm(s)}" style="left:${f(Math.max(0, Math.min(100, a)))}%"></div>`
    + `<div class="h${pSnap.e ? " snap" : ""}${b > 100 ? " off" : ""}" data-pdrag="e" tabindex="0" role="slider" aria-label="end of the period" aria-valuetext="${PERIOD.live ? "now" : hm(e)}" style="left:${f(Math.max(0, Math.min(100, b)))}%"></div>`;
  h += marks;  // the viewer's markers on top of everything: a click opens the event, a drag moves what is under it (pointerdown)
  if (pDrag?.moved) {
    if (pDrag.kind !== "e") h += `<span class="bubble" style="left:${f(Math.max(4, Math.min(96, a)))}%">${hm(s)}</span>`;
    if (pDrag.kind !== "s") h += `<span class="bubble" style="left:${f(Math.max(4, Math.min(96, b)))}%">${PERIOD.live ? "now" : hm(e)}</span>`;
  }
  if (tr.dataset.html === h) return;  // unchanged: the hover (tooltips) and the focus stay
  const focused = document.activeElement?.closest?.("#ptrack") ? document.activeElement.dataset.pdrag : null;
  tr.dataset.html = h; tr.innerHTML = h;
  if (focused) tr.querySelector(`[data-pdrag="${focused}"]`)?.focus();
  $("paxis").innerHTML = niceAxis(PV.a, PV.b, pct, fit);  // fitted: the period's start and end labelled at the edges
  keepTip();
}

function pSnapTo(t, which) {  // to a session's or an incident's edge, or now, within 9 px; else to the minute (5 min zoomed out)
  const thr = 9 * (PV.b - PV.a) / ($("ptrack").clientWidth || 1), now = nowS();
  const cands = [now, ...(S?.sessions || []).flatMap((x) => [x.started, sessEnd(x)]), ...incidentsIn(PV.a, PV.b).flatMap((i) => [i.t0 - 60, i.t1 + 60]),
    ...visitsIn(PV.a, PV.b).flatMap((v) => [v.t0, v.t1])];
  let best = null;
  for (const c of cands) if (Math.abs(c - t) < thr && (best == null || Math.abs(c - t) < Math.abs(best - t))) best = c;
  pSnap[which] = best != null;
  if (best != null) return best;
  const unit = PV.b - PV.a > 12 * HOUR ? 300 : 60;
  return Math.round(t / unit) * unit;
}
const pRedraw = () => { if (!pFrame) pFrame = requestAnimationFrame(() => { pFrame = 0; renderCams(); }); };
$("ptrack").addEventListener("pointerdown", (ev) => {
  if (ev.button > 0) return;
  let kind = ev.target.closest("[data-pdrag]")?.dataset.pdrag || null;
  if (ev.target.closest("[data-zt], .mk")) {  // a marker (the viewer): a drag moves the handle or the window under it; a click stays the marker's
    const under = ev.target.ownerDocument.elementsFromPoint(ev.clientX, ev.clientY).find((el) => el.dataset?.pdrag);
    kind = under ? under.dataset.pdrag : null;
  }
  const [s, e] = tlRange();
  pAnim++;  // stops a re-fit in progress: the zoom stays put during the drag
  pDrag = { kind, sess: ev.target.closest("[data-psess]")?.dataset.psess || null, zt: ev.target.closest("[data-zt]")?.dataset.zt || null, mk: ev.target.closest(".mk")?.dataset.t || null,
    x0: ev.clientX, left: $("ptrack").getBoundingClientRect().left, s0: s, e0: e, moved: false, w: $("ptrack").clientWidth || 1, va: PV.a, vb: PV.b };
  $("ptrack").setPointerCapture(ev.pointerId);
  if (kind) ev.target.closest("[data-pdrag]")?.focus?.({ preventScroll: true });
  ev.preventDefault();
});
$("ptrack").addEventListener("pointermove", (ev) => {
  const d = pDrag;
  if (!d || !d.kind) return;
  const dx = ev.clientX - d.x0;
  if (!d.moved && Math.abs(dx) < 4) return;
  d.moved = true;
  const dt = dx / d.w * (d.vb - d.va), now = nowS();
  pSnap = { s: false, e: false };
  let s = PERIOD.s, e = tlRange()[1];
  if (d.kind === "s") s = Math.min(pSnapTo(d.s0 + dt, "s"), e - MIN_SPAN);
  else if (d.kind === "e") e = Math.max(Math.min(pSnapTo(d.e0 + dt, "e"), now), s + MIN_SPAN);
  else { const len = d.e0 - d.s0; s = Math.min(pSnapTo(d.s0 + dt, "s"), now - len); e = s + len; }
  setPeriod(s, e, { refit: false, render: false });
  pRedraw();
});
function pDragEnd() {
  const d = pDrag;
  if (!d) return;
  pDrag = null; pSnap = { s: false, e: false };
  if (!d.moved && d.sess && d.kind !== "s" && d.kind !== "e" && !zoomFit()) {  // (the fitted viewer: a click is a moment)  // a click on a session band (not a drag): select it
    if (d.sess !== selectedSession) return openJournal(d.sess, false, false);
    const x = (S?.sessions || []).find((y) => y.id === d.sess);
    if (x) return setPeriod(x.started, sessEnd(x), { sid: x.id, live: x.ended == null });
  }
  if (!d.moved && (d.zt || (d.kind !== "s" && d.kind !== "e")) && zoomBarRoom()) {  // the viewer: a marker opens its event (even over a handle), elsewhere the capture's moment
    if (d.zt) zoomPickEvent(+d.zt); else zoomPickMoment(d.mk ? +d.mk : d.va + (d.x0 - d.left) / d.w * (d.vb - d.va));  // a key point: the capture at its start
    return;
  }
  fitBar(); renderCams(); load();
}
$("ptrack").addEventListener("pointerup", pDragEnd);
$("ptrack").addEventListener("pointercancel", pDragEnd);
$("ptrack").addEventListener("keydown", (ev) => {
  const k = ev.target.dataset?.pdrag;
  if ((k !== "s" && k !== "e") || (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight")) return;
  ev.preventDefault();
  const d = (ev.key === "ArrowLeft" ? -1 : 1) * (ev.shiftKey ? HOUR : 300), [s, e] = tlRange();
  if (k === "s") setPeriod(s + d, e); else setPeriod(s, Math.max(e + d, s + MIN_SPAN));
});
document.querySelectorAll("#pbar [data-nudge]").forEach((b) => b.addEventListener("click", () => {
  const d = +b.dataset.d * HOUR, [s, e] = tlRange();
  if (b.dataset.nudge === "s") setPeriod(s + d, e); else setPeriod(s, Math.max(e + d, s + MIN_SPAN));
}));
document.querySelectorAll("#pbar .p-wide").forEach((b) => b.onclick = () => {  // the 24 h around the period (the next change re-fits)
  if (zoomBarRoom()) {  // the viewer: zoom out widens the bar (window, handles), zoom in fits it to the period again
    pWide = !pWide;
    if (!pWide) { fitBar(); drawBar(); return; }
  }
  const [s, e] = tlRange(), c = (s + e) / 2;
  pAnim++;
  PV.a = Math.min(s - HOUR, c - 12 * HOUR); PV.b = Math.min(Math.max(e + HOUR, c + 12 * HOUR), nowS() + HOUR);
  drawBar(); load();
});
// The fitted viewer's hour axis: a drag slides the period (its length kept), like panning a map: right = earlier.
let pPan = null;
$("paxis").addEventListener("pointerdown", (ev) => {
  if (ev.button > 0 || !zoomFit()) return;
  const [s, e] = tlRange();
  pAnim++;
  pPan = { x0: ev.clientX, s0: s, len: e - s, w: $("paxis").clientWidth || 1, moved: false };
  $("paxis").setPointerCapture(ev.pointerId);
  ev.preventDefault();
});
$("paxis").addEventListener("pointermove", (ev) => {
  const p = pPan;
  if (!p) return;
  const dx = ev.clientX - p.x0;
  if (!p.moved && Math.abs(dx) < 4) return;
  p.moved = true;
  const s = Math.min(Math.round((p.s0 - dx / p.w * p.len) / 60) * 60, nowS() - p.len);
  setPeriod(s, s + p.len, { refit: false, render: false });
  const [a, b] = tlRange(); PV.a = a; PV.b = b;
  pRedraw();
});
function pPanEnd() { const p = pPan; pPan = null; if (p?.moved) { fitBar(false); renderCams(); load(); } }
$("paxis").addEventListener("pointerup", pPanEnd);
$("paxis").addEventListener("pointercancel", pPanEnd);
$("tl-period").onclick = () => { pPinned = !pPinned; updatePbarStuck(); };  // pins / unpins the bar to the top

// The live button: back to the live preset, the last `panel.timeline_hours` (3 h), its start sliding with now,
// and every card's cursor back to now (live), the film stopped.
$("p-live").onclick = () => {
  if (selectedSession && journalTab === "sessions") { selectedSession = null; renderJournal(); }  // the session no longer drives the period
  playStop();
  Object.keys(view).forEach(toLive);
  lastHours();
  renderCams();
};
