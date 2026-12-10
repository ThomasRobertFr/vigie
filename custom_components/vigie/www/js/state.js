// ---- The page's state: vigie/state's answer (S, at each poll), what each card shows (view), the names of
// the zones and modes, and what the alarm watches right now.
let S = null, imgTick = Date.now();
// "Vigie tools" opens this page with ?view=tools: Setup, Settings, Monitoring and Tests.
const VIEW = new URLSearchParams(location.search).get("view") === "tools" ? "tools" : "main";
document.body.classList.add("view-" + VIEW);
const view = {};  // room -> {t: event time or 0 for live}
const viewOf = (room) => view[room] || (view[room] = { t: 0, img: 0 });

const ALARM = {  // label, colour, icon
  disarmed: ["Disarmed", "ok", "shield-off-outline"], arming: ["Arming", "warn", "shield-sync-outline"], armed_away: ["Away", "info", "walk"],
  armed_home: ["Night", "info", "weather-night"], armed_night: ["Night", "info", "weather-night"], armed_vacation: ["Vacation", "info", "beach"],
  pending: ["Countdown", "warn", "timer-sand"], triggered: ["ALARM", "bad", "alarm-light"],
};
const LEVEL = { 0: ["quiet", ""], 1: ["courtesy", "warn"], 2: ["garden deterrence", "warn"], 3: ["alarm", "bad"] };
// A zone's name, icon and place come from vigie.yaml (zones.<key>: name, icon; the file's order), sent as
// S.zone_info.
const zoneInfo = (r) => (S && S.zone_info || []).find((z) => z.key === r);
const roomIcon = (r, dflt = "home") => { const z = zoneInfo(r); return ic(z && z.icon) || ic(dflt); };  // an icon outside MDI: the default
const SESSION_ICONS = { armed_away: "walk", armed_vacation: "beach", armed_home: "weather-night", armed_night: "weather-night", arming: "shield-sync-outline" };
const modeIcon = (mode) => ic(SESSION_ICONS[mode] || "shield-check-outline");
const SESSION_MODES = {
  armed_away: "Away",
  armed_vacation: "Vacation",
  armed_home: "Night",
  armed_night: "Night",
  arming: "Arming",
};
// A session's name: its mode, « Visit (Away) » for a visit's own session; its icon likewise
const sessionName = (s) => s?.kind === "visit" ? `Visit (${SESSION_MODES[s.mode] || "Armed"})` : (SESSION_MODES[s?.mode] || "Armed");
const sessionIcon = (s) => s?.kind === "visit" ? ic("account") : modeIcon(s?.mode);
const camRank = (r) => { const zs = S && S.zone_info || [], i = zs.findIndex((z) => z.key === r); return i < 0 ? zs.length : i; };
const roomName = (r) => { const z = zoneInfo(r); return z ? z.name : r; };

function label(entity) {
  const c = S.contacts.find((x) => x.entity === entity);
  return c ? c.label : entity.replace(/^binary_sensor\./, "");
}

function armedMode() {
  // "away" / "night" while the alarm is armed and waiting for something to happen; null otherwise
  // (disarmed, arming, countdown and alarm: see incidentState).
  const st = S.alarm?.state;
  if (st === "armed_away" || st === "armed_vacation" || st === "armed_custom_bypass") return "away";
  if (st === "armed_home" || st === "armed_night") return "night";
  return null;
}
function incidentState() {
  // "pending" (countdown) / "triggered" (alarm going off): Vigie still watches (engine.person_detected,
  // check rounds, sign), the alarm has nothing new to trigger.
  const st = S.alarm?.state;
  return st === "pending" || st === "triggered" ? st : null;
}
function contactTrigger(d) {
  // What opening this contact does now (text), or null when it can't do anything.
  const m = armedMode();
  if (m) {
    if (S.alarm?.bypassed_sensors && d.entity in S.alarm.bypassed_sensors) return null;
    if (m === "night") return "Armed: opening it → countdown, then the alarm";
    return `Armed: opening it → ${d.main ? "countdown, then the alarm" : "alarm at once"}`;
  }
  // Alarm going off (away): an opening is a human sign (engine.sign), it keeps or puts back the sirens.
  if (incidentState() === "triggered" && !S.engine.incident_night) return "Alarm: opening it → a human sign, keeps the sirens on";
  return null;  // countdown: already running, an opening changes nothing
}
function cameraTrigger(c) {
  // What the camera watches now (text), or null: garden watch (away or night), LLM check on a detection
  // (away); during the countdown and the alarm, its own person detection (trusted, the garden's too; a human
  // sign while the alarm goes off away) and the check rounds. Visitor mode: detections are recorded.
  if (c.privacy?.state === "on" || S.engine.lost.includes(c.room)) return null;
  const m = armedMode(), visitor = S.engine.visitor;
  if (m) {
    if (visitor) return c.person && (c.garden || m === "away") ? "detection recorded (visitor mode)" : null;
    if (c.garden) return "garden watch";
    return m === "away" && c.person ? "detection → LLM check" : null;
  }
  const inc = incidentState();
  if (!inc) return null;
  const parts = [], sign = inc === "triggered" && !S.engine.incident_night;
  if (c.person) {
    if (visitor) parts.push("detection recorded (visitor mode)" + (sign ? ", a human sign" : ""));
    else parts.push("detection → person notified" + (sign ? ", a human sign" : ""));  // the garden too: it's closed
  }
  if (inc === "triggered" && c.check && !S.engine.visitor && !(S.engine.incident_night && c.night === "off")) parts.push("LLM check every round");
  return parts.length ? parts.join(", ") : null;
}

function recentOf(kind, key) {
  // Incidents of the last 5 min in the arm session (server side: kept across restarts), newest first.
  return (S.recent && S.recent[kind] && S.recent[kind][key]) || [];
}
const isBypassed = (d) => !!(S.alarm?.bypassed_sensors && d.entity in S.alarm.bypassed_sensors);

function checkText(c) {  // checkSummary, as plain text (tooltips)
  const entries = Object.entries(c.rooms || {});
  return entries.length ? entries.map(([r, st]) => `${roomName(r)} ${st}`).join(" · ") : "no camera";
}
function checkSummary(c) {
  const entries = Object.entries(c.rooms || {});
  if (!entries.length) return "no camera";
  return entries.map(([r, st]) => {
    const bad = st.startsWith("human") || st.includes("changes"), warn = st === "no image" || st === "LLM unavailable";
    return `${esc(roomName(r))} <span style="color:var(${bad ? "--bad" : warn ? "--warn" : "--muted"})">${esc(st)}</span>`;
  }).join(" · ");
}

function captureCounts(c) {  // [images, failed] of a capture
  return Object.values(c.stats).reduce((a, s) => [a[0] + s.direct[0] + s.hd[0], a[1] + s.direct[1] + s.hd[1]], [0, 0]);
}
function captureLine() {  // the Engine card's Capture line
  const c = S.capture;
  if (!c) return "";
  const n = captureCounts(c);
  return `${c.incident ? `${c.test ? "test capture" : "incident capture"} started ${ago(c.started)} → <span class="muted">${esc(c.folder)}</span> (to Drive)` : `capture since ${ago(c.started)} (local only)`}: ${n[0]} images${n[1] ? `, ${n[1]} failed` : ""}`;
}
function captureText() {
  const c = S.capture, n = captureCounts(c);
  return `${c.incident ? (c.test ? "Test capture" : "Incident capture") + ` started ${ago(c.started)}` : `Capture since ${ago(c.started)}`}: ${n[0]} images${n[1] ? `, ${n[1]} failed` : ""}`;
}
