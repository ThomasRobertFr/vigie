// ---- Metrics & monitoring (Vigie tools): the engine, cloud today, each camera's image requests, storage, WhatsApp.
// ---- engine (Vigie tools): its level, then one line per stage, always there. A running stage shows what the
// engine's snapshot says, as it says it (no engine rule is worked out here); an idle one says what the line will
// show and the settings it goes by (config.engine: values only), so a quiet card still tells what to expect.
const engSpan = (s) => typeof s !== "number" ? "?" : s % 3600 === 0 ? `${s / 3600} h` : s >= 120 && s % 60 === 0 ? `${s / 60} min` : `${s} s`;  // "?": an HA not restarted since config.engine
function engineRow(icon, name, html) {
  return `<div class="eng-row">${ic(icon)}<b>${name}</b><span>${html}</span></div>`;
}
const engIdle = (what, then) => `<span class="muted">${what} · ${then}</span>`;
function renderMetrics(e, a) {
  const C = S.config?.engine || {}, G = C.garden || {}, now = Date.now() / 1000;
  const ladder = Object.entries(LEVEL).map(([n, [name, cls]]) =>
    `<span class="pill ${+n === e.level ? cls || "info" : "eng-off"}">${esc(name)}</span>`).join(`<span class="muted">›</span>`);
  const rows = [];
  rows.push(engineRow("timer-sand", "Countdown", e.countdown && a.delay
    ? `${esc(e.countdown)} countdown · ${leftClock(a.since + a.delay)} left to disarm`
    : engIdle("idle", `will show the time left to disarm · entry delay ${engSpan(C.entry)}`)));
  if (S.config?.garden) {
    const g = e.garden || {};
    rows.push(engineRow("tree", "Garden watch", g.active
      ? `watched since ${ago(g.first)} · last seen ${ago(g.last)} · sound from ${hhmmss(g.level2_at)}, full alarm from ${hhmmss(g.alarm_at)} if still seen`
      : engIdle("idle", `will show the watch and its next steps · sound after ${engSpan(G.level2_after)}, `
        + `full alarm after ${engSpan(G.alarm_after)}, ends after ${engSpan(G.end_after)} with nobody seen`)));
  }
  rows.push(engineRow("alarm-light", "Alarm", e.incident
    ? `${e.incident_night ? "night" : "away"} incident since ${ago(a.since)} · sirens ${e.sirens_on ? "on" : "stopped"}`
      + (e.sustain_until && e.sustain_until > now ? ` · they stop in ${leftClock(e.sustain_until)} (last human sign ${ago(e.last_sign)})` : "")
      + (e.strong_until && e.strong_until > now ? ` · <span style="color:var(--bad)">tamper</span>` : "")
    : engIdle("idle", `will show the incident and when the sirens stop · sirens for ${engSpan(C.sustain)} after the last human sign, `
      + `${engSpan(C.night_sirens_for)} at night`)));
  const locks = Object.keys(e.pc_locks || {});
  rows.push(engineRow("robot-outline", "LLM checks", locks.length
    ? `${locks.map(roomName).map(esc).join(", ")} <span class="muted">· one check per zone per ${engSpan(C.lock)}</span>`
    : engIdle("none running", `will show the zones the vision model is checking · one per zone per ${engSpan(C.lock)}`)));
  rows.push(engineRow("cctv", "Camera check", S.last_check
    ? `${ago(S.last_check.t)}: ${checkSummary(S.last_check)}`
    : engIdle("none since start-up", `will show each camera's last answer`
      + (S.config?.garden ? ` · the garden every ${engSpan(G.check_every)} while watched` : ""))));
  // the capture runs all the time (local images); during an incident it also goes to Drive
  const K = C.capture || {};
  const toDrive = S.drive ? ` · to Drive during an incident${K.backfill ? `, with the ${engSpan(K.backfill)} before` : ""}` : "";
  rows.push(engineRow("filmstrip", "Capture", S.capture ? captureLine() + (S.capture.incident ? "" : `<span class="muted">${toDrive}</span>`)
    : engIdle("not started", K.cameras ? `${K.cameras} camera${K.cameras > 1 ? "s" : ""}, an image every ${engSpan(K.every)}${toDrive}`
      : "no camera has capture on")));
  $("s-engine").innerHTML = `<div class="eng-ladder">${ladder}</div>` + rows.join("");
  renderCloud();
  renderStorage();
  renderWhatsApp();
}

function renderCloud() {
  const today = new Date().toLocaleDateString("en-CA");  // YYYY-MM-DD, like the server's day
  const L = S.llm_stats || {}, U = S.uploads || {};
  const models = L.day === today ? Object.entries(L.models || {}) : [];
  const k = (n) => n >= 1000 ? `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}k` : `${n}`;
  const rows = models.map(([m, x]) => `<div class="small">${esc(m)}: ${x.calls} call${x.calls === 1 ? "" : "s"}`
    + `${x.errors ? ` <span style="color:var(--warn)">(${x.errors} failed)</span>` : ""}`
    + ` <span class="muted">· ${k(x.in)} in / ${k(x.out)} out tokens</span></div>`).join("");
  const le = L.last_error, ue = U.last_error;
  const up = U.day === today ? U : { ok: 0, failed: 0, bytes: 0 };
  $("s-cloud").innerHTML = `<div class="small"><b>LLM</b></div>${rows || `<div class="small muted">no call today</div>`}
    ${le ? `<div class="small muted">last error ${ago(le.t)}: ${esc(le.model)} ${esc(le.kind)}</div>` : ""}
    <div class="small" style="margin-top:6px"><b>Drive</b> ${up.ok} file${up.ok === 1 ? "" : "s"} (${(up.bytes / 1e6).toFixed(1)} MB)`
    + `${up.failed ? ` <span style="color:var(--bad)">· ${up.failed} failed</span>` : ""}</div>
    <div class="small muted">last upload ${ago(U.last_ok)}${S.drive ? "" : " · <span style=\"color:var(--bad)\">Drive not configured</span>"}</div>
    ${ue ? `<div class="small muted">last error ${ago(ue.t)}: ${esc(ue.file)} ${esc(ue.error)}</div>` : ""}`;
}

// Disk use per retention category (vigie/state `storage`: core.retention.storage_usage, measured hourly and after
// a purge that deleted something). The rules' durations come with it, so the labels follow vigie.yaml.
function renderStorage() {
  const T = S.storage, el = $("s-storage");
  if (!T) { el.innerHTML = `<div class="small muted">Measuring… (a minute after start-up, then every hour)</div>`; return; }
  const R = T.rules || {};
  const span = (s) => s % 86400 === 0 ? `${s / 86400} d` : s % 3600 === 0 ? `${s / 3600} h` : `${Math.round(s / 60)} min`;
  const size = (b) => b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.round(b / 1e6)} MB`;
  const LABELS = {
    capture_full: ["Capture, every image", `up to ${span(R.full || 0)}`],
    capture_thinned: ["Capture, thinned", `one per camera per ${span(R.thin_every || 0)}, up to ${span(R.thin_until || 0)}`],
    capture_old: ["Capture, events and incidents", `kept pictures only, up to ${span(R.keep || 0)}`],
    recordings: ["Camera recordings", `up to ${span(R.recordings || 0)}`],
    other: ["Other pictures", `checks, doors, snapshots`],
    temporary: ["Backfill archives", "while uploading"],
  };
  const max = Math.max(1, ...Object.values(T.by).map((v) => v[1]));
  const rows = Object.entries(LABELS).map(([k, [name, rule]]) => {
    const [n, b] = T.by[k] || [0, 0];
    return `<div class="small" title="${esc(rule)} · ${n.toLocaleString()} files"><div style="display:flex;justify-content:space-between;gap:8px">`
      + `<span>${esc(name)} <span class="muted">· ${esc(rule)}</span></span><b>${size(b)}</b></div>`
      + `<div style="height:4px;border-radius:2px;background:var(--soft2);margin:2px 0 5px"><div style="height:100%;width:${(100 * b / max).toFixed(1)}%;border-radius:2px;background:var(--accent)"></div></div></div>`;
  }).join("");
  const [total, used, free] = T.disk || [];
  el.innerHTML = rows
    + `<div class="small"><b>Pictures ${size(T.bytes)}</b> <span class="muted">· ${T.files.toLocaleString()} files</span>`
    + `${T.journal != null ? ` · journal ${size(T.journal)}` : ""}</div>`
    + (total ? `<div class="small muted">disk ${size(used)} used of ${size(total)} · ${size(free)} free</div>` : "")
    + `<div class="small muted">measured ${ago(T.at)} (${T.took} s)</div>`;
}

// A configured chat's name, as WhatsApp gave it, else what it is ("Alert group …2198")
function waChatName(c) {
  const KIND = { alert: "Alert group", visitor: "Visitor chat", test: "Your test chat" };
  return c.name ? esc(c.name) : `<span class="muted">${esc(KIND[c.kind] || c.kind)} ${esc(c.id.replace(/@.*/, ""))}</span>`;
}
// The configured chats as WAHA named them at the last check: a wrong id or a chat Vigie's number left shows here.
function waChats(W) {
  if (!W.chats) return `<span class="muted small">Press Check to list the chats.</span>`;
  const KIND = { alert: "Alert group", visitor: "Visitor chat", test: "Your test chat" };
  return W.chats.map((c) => `<div class="small">${esc(KIND[c.kind] || c.kind)}: ${c.error
    ? `<span style="color:var(--bad)">${esc(c.id)} not found (${esc(c.error)})</span>`
    : `<b>${waChatName(c)}</b>${c.members != null ? ` <span class="muted">· ${c.members} member${c.members === 1 ? "" : "s"}</span>` : ""}`}</div>`).join("");
}

function renderWhatsApp() {
  const W = S.whatsapp;
  $("c-wa").hidden = $("t-wa").hidden = $("t-wa-adv").hidden = !W;
  if (!W) return;
  $("t-wa-test").hidden = !W.test;
  $("t-wa-visitor").hidden = !W.visitor;
  const today = new Date().toLocaleDateString("en-CA"), day = W.day === today;
  const st = W.ok === true ? `<span class="pill ok">${ic("check")} connected</span>`
    : W.ok === false ? `<span class="pill bad">${ic("alert-outline")} ${esc(W.status_text || "down")}</span>`
    : `<span class="pill">not checked yet</span>`;
  $("t-wa-st").innerHTML = st;  // the Tests tab's WhatsApp row, and its chats as WhatsApp knows them
  $("t-wa-chats").innerHTML = waChats(W);
  $("s-wa").innerHTML = `<div>${st}</div>
    <div class="small muted">checked ${ago(W.checked)} · WAHA session ${esc(W.status || "?")} · checked daily at 12:00</div>
    <div class="small" style="margin-top:6px">Sent today: ${day ? W.sent : 0}${day && W.failed ? ` <span style="color:var(--bad)">· ${W.failed} failed</span>` : ""}</div>
    <div class="small muted">last sent ${ago(W.last_ok)} · last received ${ago(W.last_in)}</div>
    ${W.last_error ? `<div class="small muted">last error ${ago(W.last_error.t)}: ${esc(W.last_error.error)}</div>` : ""}
    <div class="small muted">chats: ${[W.alert && `${W.alert} alert group${W.alert > 1 ? "s" : ""}`, W.visitor && `${W.visitor} visitor chat${W.visitor > 1 ? "s" : ""}`, W.test && "test"].filter(Boolean).join(", ")}</div>`;
  // the replay picker: the sessions where the alarm went off, newest first (kept if unchanged)
  const sess = (S.sessions || []).filter((x) => x.triggered).reverse();
  const key = sess.map((x) => x.id).join();
  if ($("t-wa-sess").dataset.key !== key) {
    const keep = $("t-wa-sess").value;
    $("t-wa-sess").innerHTML = sess.length ? sess.map((x) => `<option value="${esc(x.id)}">${esc(new Date(x.started * 1000).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }))} · ${esc(x.mode || "")}</option>`).join("")
      : `<option value="">no alarm yet (live run)</option>`;
    if (keep && sess.some((x) => x.id === keep)) $("t-wa-sess").value = keep;
    $("t-wa-sess").dataset.key = key;
  }
}
function renderCamStats() {
  // Per camera: the recent image requests (direct, HD), backoffs, and whether it is lost.
  const e = S.engine, cams = [...S.cameras].sort((a, b) => camRank(a.room) - camRank(b.room));
  $("cam-stats").innerHTML = cams.map((c) => {
    const flags = e.lost.includes(c.room) ? `<span class="pill bad">lost</span>` : "";
    return `<tr><td class="small">${esc(roomName(c.room))}</td><td>${imageStats(c.images) || `<span class="small muted">no request</span>`}</td><td>${flags}</td></tr>`;
  }).join("");
}

function imageStats(im) {
  // Recent requests to the camera: successes, median (p95) duration, backoff.
  if (!im) return "";
  const part = (k, name) => {
    const s = im[k];
    if (!s) return "";
    const t = s.p50 != null ? ` · ${s.p50} s${s.p95 != null && s.p95 !== s.p50 ? ` (p95 ${s.p95})` : ""}` : "";
    const err = s.last_error ? ` title="last error ${esc(ago(s.last_error.t))}: ${esc(s.last_error.error)}"` : "";
    return `<span${err} class="${s.ok < s.n ? "" : "muted"}">${name} ${s.ok}/${s.n}${t}</span>`;
  };
  const back = Object.entries(im.backoff_until || {}).map(([k, t]) => `<span class="pill warn">${k} paused ${dur(t - Date.now() / 1000)}</span>`);
  const parts = [part("direct", "direct"), part("hd", "HD")].filter(Boolean);
  return parts.length || back.length ? `<div class="small">${parts.join(" · ")} ${back.join(" ")}</div>` : "";
}

