// ---- The journal: one bubble per arm session and one for the system events; the selected one's events below.
let journalTab = "sessions";  // "sessions" | "system"
let selectedSession = null;   // session id currently expanded, or null
let allSessions = false;       // the journal shows the last JOURNAL_SHOWN sessions, or all of them
const JOURNAL_SHOWN = 6;
let sessionFilter = "all";    // "all" | "alerts" | "pets" | "fp"
let showActions = false;      // show detail action logs in timeline
let detailSeq = 0;

function sessionSummaryHtml(s) {
  const c = s.counts || {}, pills = [];
  const add = (n, label, cls = "") => { if (n > 0) pills.push(`<span class="pill sm ${cls}">${n} ${label}</span>`); };
  add(c.human, ic("account-alert") + " human", "bad");
  add(c.likely_human, ic("account-question") + " likely human", "warn");
  add(c.possible_human, ic("help-circle-outline") + " possible human", "warn");
  add(c.pet, ic("cat") + " pet", "info");
  add(c.false_positive, ic("check-circle-outline") + " nobody", "ok");
  add(c.trace, ic("camera-outline") + " trace", "");
  add(c.contact, ic("door-open") + " door/window", "");
  add(c.garden, ic("tree") + " garden", "warn");
  add(c.tamper, ic("cctv-off") + " tamper", "bad");
  // the visit's own countdown and alarm aren't alerts (the visitor pill says it)
  if (!visitAlarms(s).length || (s.incidents || []).some((i) => i.kind === "alarm" && !i.visit)) add(c.alarm, ic("bell-ring-outline") + " alert", "warn");
  return pills.length ? pills.join("") : `<span class="muted small">Quiet</span>`;
}

// The alarm going off (or a countdown) in visitor mode is the visit itself, silent: shown as a visit, never as
// an alarm (server side: incident_spans' "visit").
const visitAlarms = (s) => (s?.incidents || []).filter((i) => i.kind === "alarm" && i.visit);
function sessionLevel(s) {  // peak_level without the visit: then from the incidents that aren't it
  if (!visitAlarms(s).length) return s.triggered ? 3 : s.peak_level || 0;
  return Math.max(0, ...(s.incidents || []).filter((i) => !i.visit).map((i) => i.kind === "garden" ? 2 : i.level));
}
function visitAlarmAt(t) {  // an alarm event at t belongs to a visit's alarm span
  const s = (S?.sessions || []).find((x) => x.started <= t && t <= sessEnd(x) + 1);
  return visitAlarms(s).some((i) => i.t0 <= t && t <= (i.t1 ?? Infinity));
}
const visitorPill = (s) => s?.kind === "visit"
  ? `<span class="pill sm visit">${ic("account")} visit</span>`
  : visitAlarms(s).length
  ? `<span class="pill sm visit">${ic("account")} visitor</span>`
  : s?.visitor ? `<span class="pill sm warn">${ic("account")} visitor</span>` : "";

function sessionHeadBadge(s) {
  if (s.ended == null) return `<span class="pill sm info">Active</span>`;
  const lvl = sessionLevel(s);
  if (lvl >= 3) return `<span class="pill sm bad">ALARM</span>`;
  if (lvl === 2) return `<span class="pill sm warn">Garden</span>`;
  if (lvl === 1) return `<span class="pill sm warn">Countdown</span>`;
  if (s.end_reason === "cancelled") return `<span class="pill sm">Cancelled</span>`;
  return "";
}

function eventMatchesFilter(ev, filter) {
  if (ev.kind === "action" && ev.detail && !showActions) return false;
  if (filter === "alerts") {
    const isCamAlert = ev.kind === "camera" && ["human", "likely_human", "possible_human"].includes(ev.status);
    const isSecAlert = ev.kind === "contact" || ev.kind === "tamper" || ev.kind === "garden" || ev.kind === "summary"
      || (ev.kind === "alarm" && ["pending", "bypass_countdown", "triggered"].includes(ev.milestone));
    if (!isCamAlert && !isSecAlert) return false;
  } else if (filter === "pets") {
    if (!(ev.kind === "camera" && ev.status === "pet")) return false;
  } else if (filter === "fp") {
    if (!(ev.kind === "camera" && ev.status === "false_positive")) return false;
  }
  return true;
}

function alarmMilestoneText(ev) {
  const m = ev.milestone;
  if (["pending", "bypass_countdown", "triggered"].includes(m) && visitAlarmAt(ev.t)) {  // the visit, not an alarm
    if (m === "triggered") return `${ic("account")} <b style="color:var(--span-visit)">Visit</b>: the alarm went off in visitor mode, silent (recorded, no siren or alert)`;
    return `${ic("account")} <b style="color:var(--span-visit)">Visit</b>: countdown in visitor mode${ev.sensors?.length ? ` (${esc(ev.sensors.join(", "))})` : ""}`;
  }
  if (m === "visit_started") return `${ic("account")} <b style="color:var(--span-visit)">Visit started</b>${ev.by ? ` · ${esc(ev.by)}` : ""} (recorded, never a countdown)`;
  if (m === "visit_ended") return `${ic("account")} <b style="color:var(--span-visit)">Visit over</b>${ev.by ? ` · ${esc(ev.by)}` : ""}`;
  if (m === "arming") return `${ic("shield-sync-outline")} Arming (${esc(SESSION_MODES[ev.mode] || ev.mode || "?")})${ev.by ? ` · by ${esc(ev.by)}` : ""}`;
  if (m === "armed" || m === "rearmed") return `${ic("lock")} ${m === "rearmed" ? "Back to armed" : "Armed"} (${esc(SESSION_MODES[ev.mode] || ev.mode || "?")})${ev.bypassed?.length ? ` · bypassed: ${esc(ev.bypassed.join(", "))}` : ""}`;
  if (m === "resumed") return `${ic("restart")} Resumed on startup (${esc(ev.state)}${ev.mode ? ` · ${esc(SESSION_MODES[ev.mode] || ev.mode)}` : ""})`;
  if (m === "pending") return `${ic("timer-sand")} <b>Countdown started</b>${ev.delay ? ` (${Math.round(ev.delay)} s)` : ""}${ev.sensors?.length ? `: ${esc(ev.sensors.join(", "))}` : ""}`;
  if (m === "bypass_countdown") return `${ic("timer-sand")} <b>Bypassed contact countdown</b>${ev.delay ? ` (${Math.round(ev.delay)} s)` : ""}`;
  if (m === "triggered") return `${ic("alarm-light")} <b style="color:var(--bad)">Alarm triggered</b>${ev.reason ? `: ${esc(ev.reason)}` : ""}`;
  if (m === "disarmed") return `${ic("lock-open-variant")} ${ev.end_reason === "cancelled" ? "Arming cancelled (disarmed)" : "Disarmed"}${ev.by ? ` · by ${esc(ev.by)}` : ""}`;
  if (m === "closed_on_startup") return `${ic("lock-open-variant")} Session closed on startup (alarm already disarmed)`;
  return `${ic("shield-check-outline")} ${esc(m || ev.state || "alarm")}`;
}

function nonCamEventHtml(ev) {
  if (ev.kind === "alarm") return alarmMilestoneText(ev);
  if (ev.kind === "contact") {
    return `${ic("door-open")} <b>${esc(ev.label || ev.entity)}</b> opened`
      + `${ev.bypassed ? ` <span class="pill sm warn">bypassed</span>` : ""}`
      + `${ev.alarm ? ` <span class="muted small">(${esc(ev.alarm)})</span>` : ""}`;
  }
  if (ev.kind === "garden") {
    const m = ev.milestone;
    if (m === "started") return `${ic("tree")} <b>Garden watch started</b> (level 1)`;
    if (m === "level2") return `${ic("tree")} <b>Garden watch escalated</b> (level 2)`;
    if (m === "level3") return `${ic("tree")} <b style="color:var(--bad)">Garden watch triggered alarm</b>`;
    if (m === "ended") return `${ic("tree")} Garden watch ended (nobody seen)`;
    return `${ic("tree")} Garden: ${esc(m || "")}`;
  }
  if (ev.kind === "tamper") {
    const e = ev.event;
    if (e === "camera_lost") return `${ic("cctv-off")} <b style="color:var(--bad)">Camera ${esc(roomName(ev.room))} unreachable</b>`;
    if (e === "camera_back") return `${ic("cctv")} Camera ${esc(roomName(ev.room))} back online`;
    if (e === "siren_lost") return `${ic("bell-off-outline")} <b style="color:var(--bad)">Siren ${esc(ev.siren)} unreachable</b>`;
    if (e === "siren_back") return `${ic("bell-ring-outline")} Siren ${esc(ev.siren)} back online`;
    if (e === "sirens_unreachable_at_arming") return `${ic("bell-off-outline")} <b style="color:var(--warn)">Sirens unreachable at arming:</b> ${esc((ev.sirens || []).join(", "))}`;
    if (e === "internet_lost") return `${ic("web-off")} <b style="color:var(--bad)">Internet connection lost</b>`;
    if (e === "internet_back") return `${ic("web")} Internet connection restored`;
    if (e === "light_on") return `${ic("lightbulb-on-outline")} Light switched on during alarm: ${esc(ev.entity)}`;
    if (e === "cameras_unreachable_at_arming") return `${ic("cctv-off")} ${esc(ev.msg || "Cameras unreachable at arming")}`;
    return `${ic("alert-outline")} Tamper: ${esc(e || "")}`;
  }
  if (ev.kind === "summary") {
    const lk = ev.likelihood || 0, col = lk >= 0.7 ? "var(--bad)" : lk >= 0.4 ? "var(--warn)" : "var(--muted)";
    return `${ic("brain")} <b style="color:${col}">Summary · burglary ${Math.round(lk * 100)}%</b> ${esc(ev.text || "")}`
      + ` <span class="muted small">(${esc(ev.model || "")}, ${(ev.images || []).length} pictures)</span>`;
  }
  return esc(ev.msg || JSON.stringify(ev));
}

// ---- Session band (journal): the session's events on one time axis, a lane per camera plus the alarm lane
function sbColor(ev) {
  if (ev.kind === "camera") return `var(--st-${ev.pending ? "pending" : ev.status || "trace"})`;
  if (ev.kind === "alarm" && ["pending", "bypass_countdown", "triggered"].includes(ev.milestone) && visitAlarmAt(ev.t)) return "var(--span-visit)";
  if (ev.kind === "alarm") return ev.milestone === "triggered" ? "var(--bad)" : ev.milestone === "pending" || ev.milestone === "bypass_countdown" ? "var(--warn)" : "var(--muted)";
  if (ev.kind === "contact") return "var(--accent)";
  if (ev.kind === "garden") return "#2a9d8f";
  if (ev.kind === "summary") return "var(--accent)";
  return "var(--bad)";  // tamper
}
function sbMinor(ev) {
  return ev.kind === "camera" ? ev.status === "trace" || ev.status === "false_positive"
    : ev.kind === "alarm" && !["pending", "bypass_countdown", "triggered"].includes(ev.milestone);
}
function sessionBandHtml(s, events) {
  const evs = events.filter((e) => e.kind !== "action" && eventMatchesFilter(e, sessionFilter));
  if (!evs.length) return "";
  const t0 = Math.min(s.started, evs[0].t), t1 = Math.max(s.ended ?? Date.now() / 1000, evs[evs.length - 1].t, t0 + 1);
  const pct = (t) => ((t - t0) / (t1 - t0) * 100);
  const lanes = new Map();  // lane -> events
  for (const e of evs) {
    const lane = e.kind === "camera" ? e.room : "";
    (lanes.get(lane) || lanes.set(lane, []).get(lane)).push(e);
  }
  const order = [...lanes.keys()].sort((a, b) => (a === "" ? -1 : b === "" ? 1 : camRank(a) - camRank(b)));
  const rows = order.map((lane) => {
    const marks = lanes.get(lane).slice().sort((a, b) => (STATUS_RANK[a.status] ?? 3) - (STATUS_RANK[b.status] ?? 3)).map((e, i) => {
      const tip = e.kind === "camera" ? tlTip(e)
        : `<div>${nonCamEventHtml(e)}</div><div>${esc(when(e.t))}</div>`;
      return `<button class="m ${sbMinor(e) ? "minor " : ""}${e.pending ? "pending" : ""}" style="left:${pct(e.t).toFixed(2)}%;--c:${sbColor(e)}"`
        + ` data-sl="${e.t}" data-ss="${esc(s.id)}" data-tipid="sb-${lane}-${e.t}-${i}" data-tip="${esc(tip)}"></button>`;
    }).join("");
    return `<div class="sb-row"><span class="sb-lab">${lane ? esc(roomName(lane)) : "Alarm"}</span><div class="tl">${lane ? "" : spanStrip(t0, t1, pct)}${marks}</div></div>`;  // the spans once, on the alarm lane
  }).join("");
  return `<div class="sband">${rows}<div class="sb-row"><span class="sb-lab"></span><div class="tlaxis">${niceAxis(t0, t1, pct)}</div></div></div>`;
}

async function jumpToEvent(sid, t) {
  // Scroll to an event's entry in the session pop-up (showing everything if the filter hides it).
  const find = () => document.querySelector(`#tl-body .tl-item[data-t="${t}"]`);
  const show = (row) => {
    row.scrollIntoView({ block: "center", behavior: "smooth" });
    row.classList.remove("new"); void row.offsetWidth; row.classList.add("new");
  };
  const wait = async () => { for (let i = 0; i < 25 && !find(); i++) await new Promise((r) => setTimeout(r, 100)); return find(); };
  if (selectedSession === sid && find()) return show(find());
  if (selectedSession !== sid) openJournal(sid);
  let row = await wait();
  if (!row) {  // hidden by the filter or the low-level actions switch
    sessionFilter = "all";
    renderJournal();
    row = await wait();
  }
  if (row) show(row);
}

let lastTimelineKey = "";
async function renderTimeline(events, container, filter, dated = false) {
  // dated: the System / Disarmed journal spans days, so each time gets its date
  const tm = (t) => dated && t ? `${dayShort(t)} ${hhmmss(t)}` : hhmmss(t);
  const filtered = events.filter((ev) => eventMatchesFilter(ev, filter));
  const key = JSON.stringify([container.id, filtered.length, filtered[filtered.length - 1]?.t,
    filtered.reduce((n, e) => n + (e.pending ? 1 : 0), 0), filter, showActions]);
  if (key === lastTimelineKey && container.dataset.rendered === "1") return;
  lastTimelineKey = key;
  const seq = ++detailSeq;
  if (!filtered.length) {
    container.innerHTML = `<div class="muted small">No matching events.</div>`;
    container.dataset.rendered = "1";
    return;
  }
  const rows = await Promise.all(filtered.map(async (ev) => {
    if (ev.kind !== "camera") {
      return `<div class="tl-item${ev.detail ? " detail" : ""}" data-t="${ev.t}"><time>${tm(ev.t)}</time><div class="tl-main">${nonCamEventHtml(ev)}</div></div>`;
    }
    const files = [...(ev.frames || []), ...(ev.hd ? [ev.hd] : [])];
    const urls = files.length ? await Promise.all(files.map(mediaUrl)) : [];
    const cap = `${roomName(ev.room)} · ${hhmmss(ev.t)}`;
    const imgs = urls.map((u, i) => u ? `<img src="${esc(u)}" alt="" data-cap="${esc(cap)}" onerror="this.style.display='none'">` : "").join("");
    const calls = ev.calls?.length ? `<button class="small" data-calls="${esc(ev.calls.join(","))}">${ic("robot-outline")} LLM <span class="nb">${ev.calls.length}</span></button>` : "";
    const v = ev.verdict;
    const desc = v ? `${v.changes ? `<div class="small">Changes: ${esc(v.changes)}</div>` : ""}${v.description ? `<div class="small muted">${esc(v.description)}</div>` : ""}` : "";
    return `<div class="tl-item" data-t="${ev.t}"><time>${tm(ev.t)}</time><div class="tl-main">
      <div class="tl-head"><b>${esc(roomName(ev.room))}</b> ${camStatusPill(ev, true)} ${calls}</div>
      <div class="small muted">${esc(camExtraInfo(ev))}</div>
      ${desc}${imgs ? `<div class="tl-imgs">${imgs}</div>` : ""}
    </div></div>`;
  }));
  if (seq !== detailSeq) return;
  container.innerHTML = rows.join("");
  container.dataset.rendered = "1";
}

// "Thu 27 Nov · 18h → 20h · 2 h": the day, the start and end to the nearest hour, the length (minutes under an hour)
const sessionDay = (t) => { const d = new Date(t * 1000), f = (o) => d.toLocaleDateString("en-GB", o);
  return `${f({ weekday: "short" })} ${d.getDate()} ${f({ month: "short" })}`; };
const roundH = (t) => { const d = new Date(t * 1000); return `${(d.getHours() + (d.getMinutes() >= 30 ? 1 : 0)) % 24}h`; };
const roundDur = (s) => s < 3600 ? `${Math.max(1, Math.round(s / 60))} min` : `${Math.round(s / 3600)} h`;
function sessionWhen(s) {
  const end = s.ended ?? Date.now() / 1000;
  return `${sessionDay(s.started)} · ${roundH(s.started)} → ${s.ended != null ? roundH(s.ended) : "now"} · ${roundDur(end - s.started)}`;
}
function sessionTone(s) {
  if (s.ended == null) return "s-active";
  const lvl = sessionLevel(s);
  if (lvl >= 3) return "s-bad";
  if (lvl >= 1) return "s-warn";
  return s.kind === "visit" || visitAlarms(s).length ? "s-visit" : "";
}
function sessionSpan(s) {
  return s.ended != null
    ? `${when(s.started)} → ${when(s.ended)} · ${dur(s.ended - s.started)}`
    : `Started ${when(s.started)} · ${dur(Date.now() / 1000 - s.started)}`;
}

// The journal: one bubble per arm session (newest first) and one for the events outside sessions. A click opens
// its events below the list (#sess-detail) and, for a session, makes every camera timeline cover it. journalTab "system"
// or selectedSession say which one is selected (highlighted); a second click, or the ✕, unselects it.
function renderJournal() {
  const list = [...(S.sessions || [])].reverse();
  const listKey = JSON.stringify([list.map((s) => [s.id, s.ended, s.peak_level, s.event_count, s.counts, s.visitor,
    s.ended == null ? Math.floor(Date.now() / 60000) : 0]), S.system_count, selectedSession, journalTab, allSessions]);
  if ($("journal").dataset.listKey !== listKey) {
    $("journal").dataset.listKey = listKey;
    const selIdx = list.findIndex((s) => journalTab === "sessions" && s.id === selectedSession);
    const shown = allSessions || selIdx >= JOURNAL_SHOWN ? list : list.slice(0, JOURNAL_SHOWN);
    const bubbles = shown.map((s) => {
      const name = sessionName(s);
      return `<button class="sess ${sessionTone(s)}${journalTab === "sessions" && selectedSession === s.id ? " sel" : ""}" data-sess="${esc(s.id)}">
        <span class="ico">${sessionIcon(s)}</span>
        <span class="sess-main">
          <span class="sess-top"><b>${esc(name)}</b>${sessionHeadBadge(s)}${visitorPill(s)}</span>
          <span class="small muted">${esc(sessionWhen(s))}</span>
          <span class="sess-counts">${sessionSummaryHtml(s)}</span>
        </span></button>`;
    });
    if (list.length > JOURNAL_SHOWN) {
      const more = list.length - JOURNAL_SHOWN;
      bubbles.push(`<button class="sess more" data-more="1"><span class="ico">${ic(shown.length > JOURNAL_SHOWN ? "chevron-up" : "chevron-down")}</span><span class="sess-main">
        <span class="sess-top"><b>${shown.length > JOURNAL_SHOWN ? "Show fewer" : `${more} older session${more === 1 ? "" : "s"}`}</b></span>
        <span class="small muted">${shown.length > JOURNAL_SHOWN ? `back to the last ${JOURNAL_SHOWN}` : `since ${esc(sessionDay(list[list.length - 1].started))}`}</span></span></button>`);
    }
    bubbles.push(`<button class="sess${journalTab === "system" ? " sel" : ""}" data-sess="system"><span class="ico">${ic("cog")}</span><span class="sess-main">
      <span class="sess-top"><b>System / Disarmed</b></span>
      <span class="small muted">${S.system_count || 0} events outside the arm sessions</span></span></button>`);
    $("journal").innerHTML = bubbles.join("");
  }
  renderSessionDialog();
}

function renderSessionDialog() {
  const box = $("sess-detail"), sys = journalTab === "system";
  const sess = sys ? null : (S.sessions || []).find((x) => x.id === selectedSession);
  if (!sys && !sess) { box.hidden = true; return; }
  const id = sys ? "system" : sess.id;
  const evs = S.session_detail?.id === id ? S.session_detail.events : null;
  const nActions = evs ? evs.filter((e) => e.kind === "action" && e.detail).length : 0;
  const headKey = JSON.stringify(sys ? ["system", S.system_count] : [sess.id, sess.ended, sess.peak_level, sess.counts,
    sess.ended == null ? Math.floor(Date.now() / 60000) : 0]);
  if ($("sess-dlg-head").dataset.key !== headKey) {
    $("sess-dlg-head").dataset.key = headKey;
    const mode = sys ? "System / Disarmed" : sessionName(sess);
    const meta = sys ? "" : [sess.by && `by ${sess.by}`, sess.disarmed_by && `disarmed by ${sess.disarmed_by}`,
      sess.bypassed?.length && `bypassed: ${sess.bypassed.join(", ")}`].filter(Boolean).join(" · ");
    $("sess-dlg-head").innerHTML = `<span class="ico">${sys ? ic("cog") : sessionIcon(sess)}</span>
      <div class="t"><b>${esc(mode)} ${sys ? "" : sessionHeadBadge(sess) + visitorPill(sess)}</b>
        <span class="small muted">${esc(sys ? `${S.system_count || 0} events outside the arm sessions` : sessionSpan(sess))}${meta ? ` · ${esc(meta)}` : ""}</span>
        ${sys ? "" : `<span class="sess-counts" style="margin-top:4px">${sessionSummaryHtml(sess)}</span>`}</div>
      ${sys || sess.ended == null ? "" : `<button class="dlg-close" data-sessdel="${esc(sess.id)}">${ic("delete-outline")}</button>`}
      <button class="dlg-close" data-dlgclose="1">${ic("close")}</button>`;
  }
  const bodyKey = JSON.stringify([id, sessionFilter, showActions, !!evs, nActions]);
  const body = $("sess-dlg-body");
  if (body.dataset.key !== bodyKey) {
    body.dataset.key = bodyKey;
    lastTimelineKey = "";
    body.innerHTML = sys
      ? `<div class="tl-bar"><label class="small muted"><input type="checkbox" id="tl-actions" ${showActions ? "checked" : ""}> show low-level actions${evs ? ` (${nActions})` : ""}</label></div>
         <div class="card"><div id="tl-body"><span class="muted small">${evs ? "" : "Loading…"}</span></div></div>`
      : `<div id="sess-band"></div>
         <div class="tl-bar">
           <button class="${sessionFilter === "all" ? "on" : ""}" data-sfilt="all">All</button>
           <button class="${sessionFilter === "alerts" ? "on" : ""}" data-sfilt="alerts">Humans & alerts</button>
           <button class="${sessionFilter === "pets" ? "on" : ""}" data-sfilt="pets">Pets</button>
           <button class="${sessionFilter === "fp" ? "on" : ""}" data-sfilt="fp">Nobody</button>
           <span style="flex:1"></span>
           <label class="small muted"><input type="checkbox" id="tl-actions" ${showActions ? "checked" : ""}> low-level actions${evs ? ` (${nActions})` : ""}</label>
         </div>
         <div class="card"><div id="tl-body"><span class="muted small">${evs ? "" : "Loading timeline…"}</span></div></div>`;
  }
  box.hidden = false;
  if (!evs) return;
  if (sys) { renderTimeline([...evs].reverse(), $("tl-body"), "all", true); return; }
  const band = $("sess-band");
  if (band) {  // redrawn when the events, the filter or (for an open session) the minute change
    const key = JSON.stringify([sess.id, evs.length, evs[evs.length - 1]?.t, sess.ended, sessionFilter, sess.ended == null ? Math.floor(Date.now() / 30000) : 0]);
    if (band.dataset.key !== key) { band.dataset.key = key; band.innerHTML = sessionBandHtml(sess, evs); keepTip(); }
  }
  renderTimeline(evs, $("tl-body"), sessionFilter);
}

function openJournal(id, toggle = false, scroll = true) {
  if (toggle && (id === "system" ? journalTab === "system" : journalTab === "sessions" && selectedSession === id)) return closeJournal();
  if (id === "system") { journalTab = "system"; selectedSession = null; }
  else {  // a session: the camera timelines cover it (period mode)
    journalTab = "sessions"; selectedSession = id;
    const s = (S?.sessions || []).find((x) => x.id === id);
    if (s) setPeriod(s.started, s.ended ?? nowS(), { sid: id, live: s.ended == null, render: false });
  }
  $("sess-dlg-head").dataset.key = ""; $("sess-dlg-body").dataset.key = "";
  renderJournal(); renderCams(); load();
  if (scroll) requestAnimationFrame(() => $("sess-detail").scrollIntoView({ behavior: "smooth", block: "nearest" }));
}
function closeJournal() {
  if (!selectedSession && journalTab !== "system") return;
  if (PERIOD.sid && PERIOD.sid === selectedSession) lastHours({ render: false });  // the period came from it, unchanged since
  selectedSession = null; journalTab = "sessions";
  renderJournal(); renderCams(); load();
}

// Deleting a session: a modal with the two ways to delete it, or cancel (Esc and the backdrop cancel too).
function askDeleteSession(id) {
  const d = $("del-dlg"), sess = (S.sessions || []).find((x) => x.id === id);
  $("del-dlg-sub").textContent = sess ? sessionSpan(sess) : `Session ${id}`;
  d.returnValue = "";
  d.onclose = () => {
    const how = d.returnValue;
    if (how !== "session" && how !== "pictures") return;
    closeJournal();
    run(how === "pictures" ? "Delete session and pictures" : "Delete session",
        () => svc("delete_session", { session_id: id, pictures: how === "pictures" }));
  };
  d.showModal();
}
$("del-dlg").onclick = (ev) => { if (ev.target === $("del-dlg")) $("del-dlg").close(); };  // backdrop
document.addEventListener("change", (ev) => {
  if (ev.target.id === "tl-actions") {
    showActions = ev.target.checked;
    renderJournal();
  }
});
