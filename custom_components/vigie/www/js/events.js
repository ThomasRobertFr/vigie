// ---- An event, described: its colour on a timeline, its pill, its tooltip, its details, its pictures.
const STATUS_RANK = { trace: 0, false_positive: 1, pet: 2, possible_human: 3, likely_human: 4, human: 5 };  // drawn last = on top
const CAM_STATUS = {
  human: { label: "Human", icon: ic("account-alert"), cls: "bad" },
  likely_human: { label: "Likely human", icon: ic("account-question"), cls: "warn" },
  possible_human: { label: "Possible human", icon: ic("help-circle-outline"), cls: "warn" },
  pet: { label: "Pet", icon: ic("cat"), cls: "info" },
  false_positive: { label: "Nobody", icon: ic("check-circle-outline"), cls: "ok" },
  trace: { label: "Trace", icon: ic("camera-outline"), cls: "" },
};
const WHY_TEXT = {
  // started by a zone sensor (the sensor itself is named before: ev.sensor_name); what was done about it
  sensor_llm: "checked by the LLM",
  sensor_trusted: "trusted, no LLM",
  sensor_recorded: "recorded, no LLM",
  sensor_cooldown: "LLM skipped: cooldown",
  sensor_garden_watch: "LLM skipped: garden watch",
  sensor_alarm_active: "trusted: alarm active",
  sensor_visitor: "visitor mode: recorded, no LLM",
  // legacy names, still found in older stored events
  camera_person: "Camera person detection",
  camera_detect: "Camera detection (trusted: no LLM)",
  camera_record: "Camera detection (recorded, no LLM)",
  lock: "Camera detection (LLM skipped: cooldown)",
  garden_active: "Camera detection (LLM skipped: garden watch)",
  alarm_trusted: "Camera detection (trusted: alarm active)",
  visitor: "Camera detection (visitor mode: recorded, no LLM)",
  alarm_check: "Periodic alarm check",
  recording: "Camera's own recording",
  contact: "Door or window (pictures: SD + HD, 2 s apart)",
  garden_watch: "Garden watch check",
  manual: "Manual check",
};

// A timeline entry's colour (--st-*): a check running, a door, an area event (tampering, Vigie's actions), else its status.
function evSt(ev) {
  if (ev.pending) return "pending";
  if (ev.mode === "contact") return "contact";
  if (ev.mode === "area") return ev.area === "tamper" && ev.event !== "camera_back" ? "tamper" : "area";
  return ev.status || "trace";
}

// An area event (core/area.py): something that happened where the camera looks, from the journal.
function areaMeta(ev) {
  const e = ev.event, ent = ev.entity ? (S.contacts.find((x) => x.entity === ev.entity)?.label || ev.entity.replace(/^light\./, "")) : "";
  if (ev.area === "tamper") {
    if (e === "camera_lost") return { label: "Camera unreachable", icon: ic("cctv-off"), cls: "bad" };
    if (e === "camera_back") return { label: "Camera back online", icon: ic("cctv"), cls: "" };
    if (e === "cameras_unreachable_at_arming") return { label: "Unreachable at arming", icon: ic("cctv-off"), cls: "warn" };
    if (e === "siren_lost") return { label: `Siren ${ev.siren} unreachable`, icon: ic("bell-off-outline"), cls: "bad" };
    if (e === "siren_back") return { label: `Siren ${ev.siren} back online`, icon: ic("bell-ring-outline"), cls: "" };
    if (e === "sirens_unreachable_at_arming") return { label: "Siren unreachable at arming", icon: ic("bell-off-outline"), cls: "warn" };
    if (e === "light_on") return { label: `Light switched on: ${ent}`, icon: ic("lightbulb-on-outline"), cls: "bad" };
    return { label: `Tampering: ${e || ""}`, icon: ic("alert-outline"), cls: "bad" };
  }
  if (ev.area === "garden") {
    const m = ev.milestone;
    return { label: m === "started" ? "Garden watch started" : m === "level2" ? "Garden watch escalated" : m === "level3"
      ? "Garden watch: alarm" : m === "ended" ? "Garden watch ended" : `Garden: ${m || ""}`, icon: ic("tree"), cls: m === "level3" ? "bad" : "warn" };
  }
  return { label: String(ev.msg || "Vigie").replace(/^\p{Extended_Pictographic}\uFE0F?\s*/u, ""), icon: ic("shield-home"), cls: "" };  // Vigie's own action
}

function camStatusMeta(ev) {
  if (ev.pending) return { label: "Checking…", icon: ic("timer-sand"), cls: "info" };
  if (ev.mode === "area") return areaMeta(ev);
  if (ev.status === "trace" && ev.mode === "recording") return { label: "Recording", icon: ic("video-outline"), cls: "" };  // a camera's own (camera.recordings)
  if (ev.status === "trace" && ev.mode === "trace") return { label: "Snapshot", icon: ic("camera-outline"), cls: "" };  // the periodic one
  if (ev.mode === "contact") return contactMeta(ev);  // a door or window opened or closed (doors.py)
  return CAM_STATUS[ev.status] || { label: ev.status || "Trace", icon: ic("camera-outline"), cls: "" };
}

// A door or window event: "Front door opened"; "… & closed" when it closed again within the event (DOOR_MERGE),
// "+1 other" when other contacts joined it (counted once each, whatever their changes).
function contactMeta(ev) {
  const cs = ev.contacts || [], c = cs[0] || {};
  const win = /^fen/i.test(c.label || "");
  const others = new Set(cs.map((x) => x.entity).filter((e) => e !== c.entity)).size;
  const back = cs.some((x) => x.entity === c.entity && x.state !== c.state);  // the same contact changed back
  const label = `${c.label || "Contact"} ${c.state === "off" ? "closed" : "opened"}${back ? (c.state === "off" ? " & opened" : " & closed") : ""}`
    + (others ? ` +${others} other${others > 1 ? "s" : ""}` : "");
  return { label, icon: ic(c.state === "off" ? (win ? "window-closed-variant" : "door-closed") : (win ? "window-open-variant" : "door-open")), cls: "info" };
}

function camStatusPill(ev, small = false) {
  const m = camStatusMeta(ev), v = ev.verdict;
  const conf = !ev.pending && ev.status === "human" && v?.confidence != null ? ` ${(v.confidence * 100).toFixed(0)}%` : "";
  const burg = ev.burglary ? ` <span class="pill ${small ? "sm " : ""}bad">${ic("magnify")} burglary signs</span>` : "";
  return `<span class="pill ${small ? "sm " : ""}${m.cls}">${m.icon} ${esc(m.label)}${conf}</span>${burg}`;
}

function camExtraInfo(ev) {
  const parts = [];
  if (ev.mode === "area") return [ev.area === "action" ? "" : ev.msg || "", ev.alarm ? `alarm ${ev.alarm}` : ""].filter(Boolean).join(" · ");
  if (ev.sensor_name) parts.push(ev.sensor_kind ? `${ev.sensor_name} (${ev.sensor_kind})` : ev.sensor_name);
  if (ev.why) parts.push(WHY_TEXT[ev.why] || ev.why);
  if (ev.mode === "contact") parts.push((ev.contacts || []).map((c) => `${hm(c.t)}:${String(Math.floor(c.t % 60)).padStart(2, "0")} ${c.label} ${c.state === "off" ? "closed" : "opened"}`).join(", "));
  if (ev.gap != null && ev.frames?.length > 1) parts.push(`vs ${dur(ev.gap)} earlier`);
  if (ev.source && ev.source !== "direct") parts.push(`from ${ev.source}`);
  const v = ev.verdict;
  if (v) {
    const models = ev.first
      ? `${ev.first.model} (${ev.first.human ? "human" : "nobody"} ${(ev.first.confidence * 100).toFixed(0)}%) → ${v.model}`
      : `${v.model}${v.confidence != null ? ` (${(v.confidence * 100).toFixed(0)}%)` : ""}`;
    parts.push(models);
  } else if (ev.error) {
    parts.push(ev.error);
  } else if (!ev.pending && (ev.mode === "llm" || ev.mode === "check" || ev.mode === "garden")) {
    parts.push(ev.frames?.length || ev.hd ? "LLM unavailable" : "no image");
  }
  return parts.join(" · ");
}

// On the picture, bottom left: a pill with the event's kind, and one with a robot if the LLM checked it, its pictures when more than one, a film for a clip.
function evPill(ev) {
  const m = camStatusMeta(ev), v = ev.verdict, { files } = evFiles(ev);
  const conf = !ev.pending && ev.status === "human" && v?.confidence != null ? ` ${(v.confidence * 100).toFixed(0)}%` : "";
  const llm = ev.calls?.length || ev.verdict;  // checked by the LLM
  const media = [llm ? ic("robot-outline") : "", files.length > 1 ? `${files.length} ${ic("image-multiple-outline")}` : "", ev.video ? ic("filmstrip") : ""].filter(Boolean).join(" ");
  return `<span class="evpills"><span class="evpill st-${esc(evSt(ev))}">${m.icon} ${esc(m.label)}${conf}${ev.burglary ? " · " + ic("magnify") : ""}</span>`
    + `${media ? `<span class="evpill plain">${media}</span>` : ""}</span>`;
}
// A camera event's text over the viewer's picture: what the camera info says, the changes, the description (one line, a click opens it).
function evNote(ev) {
  const v = ev.verdict;
  return [camExtraInfo(ev), v?.changes ? `Changes: ${v.changes}` : "", v?.description || ""].filter(Boolean).map(esc).join(" · ");
}
// Its LLM calls, as a button in the viewer's title.
const evCallsBtn = (ev) => ev.calls?.length ? `<button class="zp" data-calls="${esc(ev.calls.join(","))}">${ic("robot-outline")} LLM <span class="nb">${ev.calls.length}</span></button>` : "";

function tlTip(ev) {
  const m = camStatusMeta(ev), v = ev.verdict;
  const conf = !ev.pending && v?.confidence != null && v.human ? ` ${(v.confidence * 100).toFixed(0)}%` : "";
  const desc = v?.description ? `<div class="muted">${esc(String(v.description).slice(0, 140))}</div>` : "";
  const chg = v?.changes ? `<div>Changes: ${esc(String(v.changes).slice(0, 120))}</div>` : "";
  const info = camExtraInfo(ev);
  return `<b><span style="color:var(--st-${evSt(ev)})">▮</span> ${m.icon} ${esc(m.label)}${conf}${ev.burglary ? " · " + ic("magnify") + " burglary signs" : ""}</b>`
    + `<div>${esc(when(ev.t))}</div>`
    + (info ? `<div class="muted">${esc(info)}</div>` : "") + chg + desc;
}

function evFiles(ev) {  // the pictures of a camera event and the one shown first
  const files = [...(ev.frames || []), ...(ev.hd ? [ev.hd] : [])];
  return { files, def: ev.hd || ev.mode === "check" || ev.mode === "garden" ? files.length - 1 : 0 };
}
