// ---- Per-camera event timeline
const tlHours = () => S?.config?.timeline_hours || 3;  // the live period's length: vigie.yaml's panel.timeline_hours
try { localStorage.removeItem("vigie_tl_hours"); } catch (_) {}  // the former hours picker's choice
function niceAxis(t0, t1, pct, edges = true) {
  // Ticks at round local times, about 6 labels; the start and the end are labelled at the edges (with the day
  // when the range crosses midnight); midnight is labelled with its day.
  const span = t1 - t0, step = [10, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400].find((x) => span / x <= 6) || 86400;
  const off = -new Date(t0 * 1000).getTimezoneOffset() * 60, fmt = (t) => step < 60 ? hhmmss(t) : hm(t);
  const crosses = dayStart(t0) !== dayStart(t1), lo = edges ? (crosses ? 22 : 15) : 3, hi = edges ? 85 : 97;
  let out = edges ? `<span class="edge-l" style="left:0;top:4px">${crosses ? shortDay(t0) + " " : ""}${fmt(t0)}</span><span class="last" style="left:100%;top:4px">${fmt(t1)}</span>` : "";
  for (let t = Math.ceil((t0 + off) / step) * step - off; t < t1; t += step) {
    const x = pct(t), mid = dayStart(t) === t;
    out += `<span class="tick" style="left:${x.toFixed(2)}%"></span>` + (x > lo && x < hi ? `<span${mid ? ' class="day"' : ""} style="left:${x.toFixed(2)}%;top:4px">${mid ? shortDay(t) : fmt(t)}</span>` : "");
  }
  return out;
}

const sessEnd = (s) => s.ended ?? nowS();
function incidentsIn(t0, t1) {  // every session's incident spans (server side: incident_spans) that overlap [t0, t1]
  return (S?.sessions || []).flatMap((s) => (s.incidents || []).map((i) => ({ ...i, t1: i.t1 ?? sessEnd(s) })))
    .filter((i) => i.t1 >= t0 && i.t0 <= t1);
}
// garden watch level 1 (warning) yellow, level 2 (siren) orange; alarm countdown amber, alarm red
// an alarm that went off in visitor mode (the visit itself): dark blue, over visitor mode's blue
const incColor = (i) => i.kind === "alarm" && i.visit ? "var(--span-visit-alarm)" : i.kind === "garden" ? (i.level >= 2 ? "var(--st-likely_human)" : "var(--st-possible_human)")
  : i.level >= 3 ? "var(--bad)" : "var(--warn)";
function visitsIn(t0, t1) {  // visitor-mode spans (vigie/state visits) that overlap [t0, t1]
  return (S?.visits || []).map((v) => ({ ...v, t1: v.t1 ?? nowS() })).filter((v) => v.t1 >= t0 && v.t0 <= t1);
}
const sessColor = (x) => ({ "s-active": "var(--accent)", "s-bad": "var(--bad)", "s-warn": "var(--warn)", "s-visit": "var(--span-visit)" }[sessionTone(x)] || "var(--muted)");
function zoneBands(t0, t1, pct) {  // a zone timeline's sessions as the period bar's: a tinted band under a coloured top line, its icon
  // and name (the name where the band is wide enough: the card is a third of the bar), visitor mode inside an arm session: that line in
  // its colour; then the incidents hatched
  const at = (a, b) => `left:${pct(a).toFixed(2)}%;width:${Math.max(0, pct(b) - pct(a)).toFixed(2)}%`;
  const sess = (S?.sessions || []).filter((x) => sessEnd(x) >= t0 && x.started <= t1);
  const visits = visitsIn(t0, t1).filter((v) => !sess.some((x) => x.kind === "visit" && Math.abs(x.started - v.t0) < 5));
  return sess.map((x) => {
    const w = pct(sessEnd(x)) - pct(x.started);
    return `<span class="ss" style="${at(x.started, sessEnd(x))};--c:${sessColor(x)}"><span class="nm">${sessionIcon(x)} ${w > 20 ? esc(sessionName(x)) : ""}</span></span>`;
  }).join("")
    + visits.map((v) => `<span class="vs" style="${at(v.t0, v.t1)}"></span>`).join("")
    + incidentsIn(t0, t1).map((i) => `<span class="inc" style="left:${pct(i.t0).toFixed(2)}%;width:${Math.max(.6, pct(i.t1) - pct(i.t0)).toFixed(2)}%;--c:${incColor(i)}"></span>`).join("");
}
function spanStrip(t0, t1, pct) {  // the line under a camera's timeline: armed, then visitor mode, then incidents on top
  const bar = (a, b, c) => `<span class="span" style="left:${pct(a).toFixed(2)}%;width:${Math.max(0, pct(b) - pct(a)).toFixed(2)}%;--c:${c}"></span>`;
  return (S?.sessions || []).filter((x) => sessEnd(x) >= t0 && x.started <= t1).map((x) => bar(x.started, sessEnd(x), "var(--span-armed)")).join("")
    + visitsIn(t0, t1).map((v) => bar(v.t0, v.t1, "var(--span-visit)")).join("")
    + incidentsIn(t0, t1).map((i) => bar(i.t0, i.t1, incColor(i))).join("");
}

// ---- Sensor key points: each zone's presence sensors (vigie.yaml zones.<name>.sensors: a camera's own person or
// motion detection, a PIR…), read from the
// recorder for the timelines' window, every 30 s at most (and at once when the window moves). One key point per
// pulse, at the moment it turns on, never merged; the off is ignored (like the person detection, it is sometimes
// missed, which would draw a long event).
const MOTION = { t0: 0, t1: 0, at: 0, busy: false, by: {} };  // by: entity -> [the moments it turned on]
function ensureMotion() {
  const ents = [...(S?.cameras || []), ...(S?.zones || [])].flatMap((c) => (c.sensors || []).map((s) => s.entity));
  if (!ents.length || MOTION.busy) return;
  const [t0, t1] = tlRange(), live = t1 >= nowS() - 5;
  const covered = t0 >= MOTION.t0 && (live ? Date.now() - MOTION.at < 30e3 : t1 <= MOTION.t1);
  if (covered && MOTION.at) return;
  MOTION.busy = true;
  const iso = (t) => new Date(t * 1000).toISOString();
  ws({ type: "history/history_during_period", start_time: iso(t0), ...(live ? {} : { end_time: iso(t1) }),
       entity_ids: ents, minimal_response: true, no_attributes: true })
    .then((r) => {
      const by = {};
      for (const e of ents) {
        const rows = r[e] || [];
        by[e] = rows.filter((x, i) => x.s === "on" && (i > 0 || x.lu > t0 + 1)).map((x) => x.lu);  // the first row: the state at t0, not a change
      }
      Object.assign(MOTION, { t0, t1, at: Date.now(), by });
      renderCams();
    })
    .catch(() => { MOTION.at = Date.now(); })  // no history: try again in 30 s
    .finally(() => { MOTION.busy = false; });
}
const motionPoints = (entity, t0, t1) => (MOTION.by[entity] || []).filter((t) => t >= t0 && t <= t1);
function motionMarks(c, t0, t1, pct) {  // every sensor of the zone, as short ticks among the events (drawn under them); the tooltip says which
  const sens = c.sensors || [];
  if (!sens.length) return "";
  const pts = sens.flatMap((s) => motionPoints(s.entity, t0, t1).map((t) => ({ t, s }))).sort((a, b) => a.t - b.t);
  return pts.map(({ t, s }) =>
    `<span class="mk" style="left:${pct(t).toFixed(2)}%" data-mk="${c.room}" data-t="${Math.round(t)}"`
      + ` data-tipid="mk-${c.room}-${Math.round(t)}-${esc(s.entity)}" data-tip="${esc(`${s.kind === "person" ? "Person" : "Motion"} · ${s.name || s.entity}${s.check ? " (starts a check)" : ""} · ${hm(t)}`)}"></span>`).join("");
}

const tlRank = (e) => e.mode === "contact" ? 0.5 : e.mode === "area" ? (evSt(e) === "tamper" ? 4.5 : 0.4)  // doors above the snapshots, tampering high
  : STATUS_RANK[e.status] ?? 0;
function timelineHtml(c, hist, selT, win = null, capAt = undefined) {
  // hist: newest first. Markers are positioned by time; the most severe is drawn on top where they overlap.
  // Bounds: the last `hours`, or the period (#pbar), or `win` ([t0, t1], drawn like a period).
  const now = nowS(), hours = tlHours(), sess = !PERIOD.last || !!win;
  const [t0, t1] = win || tlRange(), span = t1 - t0;
  const evs = hist.filter((e) => e.t >= t0 - 1 && e.t <= t1 + (sess ? 30 : 60)).sort((a, b) => tlRank(a) - tlRank(b));
  const pct = (t) => Math.max(0, Math.min(100, (t - t0) / span * 100));
  const bands = capBands(c, t0, t1, now, pct, capAt);
  const tlData = c.capture ? ` data-room="${c.room}" data-t0="${t0}" data-t1="${t1}"` : "";  // a click: the capture at that moment
  const marks = evs.map((e) => {
    const st = evSt(e);
    const minor = st === "trace" || st === "false_positive" || st === "area";
    return `<button class="m ${minor ? "minor " : ""}${e.pending ? "pending " : ""}${e.t === selT ? "sel" : ""}" style="left:${pct(e.t).toFixed(2)}%;--c:var(--st-${st})"`
      + ` data-tl="${c.room}" data-t="${e.t}" data-tipid="tl-${c.room}-${e.t}" data-tip="${esc(tlTip(e))}"></button>`;
  }).join("");
  const motion = capAt === undefined ? motionMarks(c, t0, t1, pct) : "";  // the cards' timelines, not the viewer's
  const zb = zoneBands(t0, t1, pct);
  if (sess) {
    return `<div class="tlb"><div class="tl"${tlData}>${zb}${bands}${motion}${marks}</div><div class="tlaxis">${niceAxis(t0, t1, pct)}</div></div>`;
  }
  // Axis: ticks every 30 min (hour labels) up to 4 h, hourly beyond; labels thinned so they never touch.
  const tickStep = hours <= 4 ? 1800 : 3600, labelEvery = hours <= 4 ? 3600 : hours <= 8 ? 3600 : hours <= 16 ? 7200 : 10800;
  const ticks = [];
  for (let t = Math.ceil(t0 / tickStep) * tickStep; t < now; t += tickStep) {
    const d = new Date(t * 1000), label = t % labelEvery === 0 || (labelEvery > 3600 && d.getMinutes() === 0 && d.getHours() % (labelEvery / 3600) === 0);
    const x = pct(t);
    ticks.push(`<span class="tick" style="left:${x.toFixed(2)}%"></span>` + (label && x > 4 && x < 86 ? `<span style="left:${x.toFixed(2)}%;top:4px">${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}</span>` : ""));
  }
  const axis = `<div class="tlaxis">${ticks.join("")}<span class="last" style="left:100%;top:4px;opacity:.7">now</span></div>`;
  return `<div class="tlb"><div class="tl"${tlData}>${zb}${bands}${motion}${marks}</div>${axis}</div>`;
}

function capBands(c, t0, t1, now, pct, capAt = undefined) {
  // The capture on a timeline: a line at the image shown, hatching where there is none.
  // capAt: the capture moment shown (the viewer's); undefined: the card's, null: none
  const v = view[c.room] || {};
  let curT = capAt;
  if (capAt === undefined) {  // the card's: the image it shows (its window loaded), else nothing yet
    const W = !v.t && v.cap ? capWin(c.room, v.cap.at) : null;
    curT = W && W.L.length ? W.L[capNearest(W.L, v.cap.at)].t : null;
  }
  const cur = curT != null && curT >= t0 && curT <= t1 ? `<span class="capcur" style="left:${pct(curT).toFixed(2)}%"></span>` : "";
  return cur + capGaps(c, t0, Math.min(t1, now), pct);
}
function capGaps(c, t0, t1, pct) {  // the stretches of [t0, t1] without any capture image: hatched
  if (!c.capture) return "";  // a camera the capture doesn't take: nothing to say
  const spans = (c.captures || []).map((k) => [k.t0, k.t1 ?? t1]).filter(([a, b]) => b >= t0 && a <= t1).sort((x, y) => x[0] - y[0]);
  const gaps = [];
  let at = t0;
  for (const [a, b] of spans) { if (a > at) gaps.push([at, a]); at = Math.max(at, b); }
  if (at < t1) gaps.push([at, t1]);
  return gaps.filter(([a, b]) => pct(b) - pct(a) >= 0.3).map(([a, b]) => `<span class="capgap" style="left:${pct(a).toFixed(2)}%;width:${(pct(b) - pct(a)).toFixed(2)}%"></span>`).join("");
}
function tlAt(tl, x) {  // the moment under x on a timeline (its data-t0 / data-t1: the times at its edges)
  const r = tl.getBoundingClientRect(), t0 = +tl.dataset.t0, t1 = +tl.dataset.t1;
  return t0 + Math.max(0, Math.min(1, (x - r.left) / (r.width || 1))) * (t1 - t0);
}
