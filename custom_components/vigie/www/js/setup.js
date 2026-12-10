// ---- Vigie tools: the tabs (Setup, Settings, Monitoring, Tests; the URL's #hash keeps the choice), and the
// Setup tab: vigie.yaml as the house it describes (vigie/setup, core/setup.py), with live states, what each part
// does in the chosen mode, and the problems seen now. The page only puts words on core/setup.py's codes
// (EFFECT, ISSUE: test_setup checks every code has one); what each part does comes from the engine itself.
const TABS = ["setup", "settings", "monitor", "tests"];
function showTab(tab) {
  if (!TABS.includes(tab)) tab = "setup";
  document.querySelectorAll("[data-pane]").forEach((el) => { el.hidden = el.dataset.pane !== tab; });
  document.querySelectorAll("#tabs [data-tab]").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === tab));
  if (location.hash.slice(1) !== tab) history.replaceState(null, "", "#" + tab);
  if (tab === "setup") loadSetup();
  if (tab === "monitor") loadCalls();  // llm_calls.js (same script: hoisted)
}
document.querySelectorAll("#tabs [data-tab]").forEach((b) => b.onclick = () => showTab(b.dataset.tab));
addEventListener("hashchange", () => showTab(location.hash.slice(1)));

let SETUP = null, setupMode = null, setupLoading = false;
async function loadSetup() {
  if (setupLoading) return;
  setupLoading = true;
  try { SETUP = await ws({ type: "vigie/setup" }); renderSetup(); }
  catch (e) { $("setup-zones").innerHTML = `<span class="err">${esc(e.message || e)}</span>`; }
  finally { setupLoading = false; }
}
// Live states: refreshed every 5 s while the tab shows (and a vigie_event triggers the main poll, not this).
setInterval(() => { if (VIEW === "tools" && !document.hidden && !document.querySelector('[data-pane="setup"]').hidden) loadSetup(); }, 5000);

const secs = (s) => s >= 120 && s % 60 === 0 ? `${s / 60} min` : `${s} s`;
const MODE_HELP = {
  away: () => "Armed away or vacation, nobody home: what each part sets off. Once the alarm goes off, any opening, "
    + "person or light switched on keeps the sirens going.",
  countdown: () => {
    const d = SETUP.house.delays;
    return `Away, a main door opened: ${secs(d.entry)} to disarm`
      + (d.warnings.length ? `, with spoken warnings ${d.warnings.map(secs).join(", ")} before the end` : "") + ". What else does meanwhile.";
  },
  night: () => {
    const n = SETUP.house.night, zn = (k) => SETUP.zones.find((z) => z.key === k)?.name || k;
    return "Someone sleeps here. If the alarm goes off: "
      + (n.ringing.length ? `sirens for ${secs(n.sirens_for)} in ${n.ringing.map(zn).join(", ")}, once` : "no siren rings")
      + `, and a message in ${zn(n.zone)}.`;
  },
};
// [words, colour] per effect code (core/setup.py EFFECTS)
const EFFECT = {
  countdown: ["Countdown", "warn"],
  alarm: ["Alarm at once", "bad"],
  none: ["Nothing new", "quiet"],
  check: ["Vision model checks", "info"],
  check_garden: ["Vision model checks → garden watch", "info"],
  believed: ["Believed, no model check", "warn"],
  record: ["Pictures + notification", ""],
  pictures: ["Pictures only", ""],
  trace: ["Timeline mark", "quiet"],
  rings: ["Rings", "bad"],
  silent: ["Silent", "quiet"],
  chime: ["Chimes", "warn"],
};
const effectPill = (code, extra = "") => {
  const [w, c] = EFFECT[code] || [code, ""];
  return `<span class="pill sm fx ${c}">${esc(w)}${extra}</span>`;
};
const STATE_WORDS = { on: "on", off: "off", home: "home", not_home: "away", unavailable: "unavailable", missing: "not found", unknown: "unknown" };
function stateDot(x, kind = "") {
  const st = x?.state;
  const cls = st === "missing" ? "bad" : st === "unavailable" ? "warn" : kind === "contact" && st === "on" ? "warn"
    : st === "on" || st === "home" ? "ok" : "";
  return `<span class="dot ${cls}"></span>`;
}
// An entity: its friendly name (click: HA's more-info), its id and state in the tooltip.
function entityName(x, label) {
  if (!x) return "";
  const name = label || x.name || haName(x.entity);
  const st = STATE_WORDS[x.state] || x.state;
  return `<a class="ent" data-entity="${esc(x.entity)}" data-tip="${esc(`<b>${esc(name)}</b><div class='muted'>${esc(x.entity)}</div><div>${esc(st)}${x.since ? " · " + esc(ago(x.since)) : ""}</div>`)}">${esc(name)}</a>`;
}
document.addEventListener("click", (ev) => {
  const a = ev.target.closest?.("a.ent[data-entity]");
  if (!a) return;
  try {
    window.parent.document.querySelector("home-assistant").dispatchEvent(
      new CustomEvent("hass-more-info", { detail: { entityId: a.dataset.entity }, bubbles: true, composed: true }));
  } catch (_) {}
});

const ISSUE = {  // core/setup.py's issue codes -> words; {e}: the entity, {z}: the zone, {l}: the contact's name
  missing: "{e} doesn't exist in Home Assistant",
  unavailable: "{e} is unavailable",
  unavailable_private: "{e} is unavailable (its camera is in privacy mode)",
  unavailable_since_start: "{e} is unavailable since Home Assistant started: if it only reports detections (some cameras do), it comes back at the first one; otherwise check its integration",
  open: "{l} is open: it will be bypassed if you arm now",
  no_ping: "{z}: the camera has no ping, so its loss can't be noticed (tampering)",
  no_check: "{z}: no sensor starts the camera's person check: the camera only records",
  zone_silent: "{z}: no siren here (the others still ring)",
  no_main_door: "No main door: every contact sets the alarm off at once, there is never a countdown",
  no_sirens: "No siren anywhere: the alarm can't be heard",
  night_silent: "No zone rings at night (every zone has night: check or off)",
  no_residents: "No residents: Vigie never arms or disarms by itself",
  no_internet_ping: "No internet ping: a cut line can't be noticed",
  sounds_off: "Sounds are off: the sirens won't play (Settings › Modes)",
  quiet_silent: "The silent alarm is on (Settings › Modes)",
  quiet_visit: "Visitor mode is on: nothing sets the alarm off",
};
const ISSUE_IC = { error: "alert-outline", warn: "alert-outline", info: "help-circle-outline" };
function renderHealth(issues) {
  const n = (lvl) => issues.filter((i) => i.level === lvl).length;
  const zoneName = (k) => SETUP.zones.find((z) => z.key === k)?.name || k;
  const text = (i) => (i.entity && i.zone ? `<a class="zlink" data-zone="${esc(i.zone)}">${esc(zoneName(i.zone))}</a> · ` : "") + esc(ISSUE[i.code] || i.code)
    .replace("{e}", i.entity ? entityName({ entity: i.entity, state: i.code === "missing" ? "missing" : "unavailable" }, haName(i.entity)) : "")
    .replace("{z}", `<a class="zlink" data-zone="${esc(i.zone || "")}">${esc(zoneName(i.zone))}</a>`)
    .replace("{l}", esc(i.label || ""));
  const head = n("error") ? [`${n("error")} problem${n("error") > 1 ? "s" : ""}`, "bad"]
    : n("warn") ? [`${n("warn")} warning${n("warn") > 1 ? "s" : ""}`, "warn"] : ["Ready", "ok"];
  $("setup-health").innerHTML = `<div class="card health h-${head[1]}">
    <h3>${ic(head[1] === "ok" ? "check-circle-outline" : "alert-outline")} ${head[0]}
      <span class="muted small">${issues.length ? `${n("info")} note${n("info") === 1 ? "" : "s"}` : "every entity found, nothing to report"}</span></h3>
    ${issues.length ? `<ul class="issues">${issues.map((i) => `<li class="lv-${i.level}">${ic(ISSUE_IC[i.level])}<span>${text(i)}</span></li>`).join("")}</ul>` : ""}</div>`;
}
document.addEventListener("click", (ev) => {
  const a = ev.target.closest?.("a.zlink[data-zone]");
  if (a) document.querySelector(`.zcard[data-zone="${CSS.escape(a.dataset.zone)}"]`)?.scrollIntoView({ behavior: "smooth", block: "center" });
});

function renderHouse(h) {
  const zn = (k) => esc(SETUP.zones.find((z) => z.key === k)?.name || k);
  const chip = (icon, title, body, tip = "") => `<div class="hchip"${tip ? ` data-tip="${esc(tip)}"` : ""}>${ic(icon)}<div><span class="muted small">${title}</span><div>${body}</div></div></div>`;
  const res = h.residents.length ? h.residents.map((r) => `${stateDot({ state: r.home ? "home" : "" })} ${entityName(r)}`).join(" · ") : `<span class="muted">none</span>`;
  const ex = h.delays.exit;
  // WhatsApp's chats by name (from the last connection check), else their counts
  const waSetup = (w) => w.chats ? w.chats.map((c) => `<div class="small">${ic(c.kind === "alert" ? "bullhorn" : c.kind === "test" ? "account" : "door")} ${waChatName(c)}</div>`).join("")
    : ` · WhatsApp ${w.alert} group${w.alert === 1 ? "" : "s"}`;
  const chips = [
    chip("account", "Residents", res, `When the last one leaves for ${secs(h.leave_after)}: armed away. The first one back disarms.`),
    chip("timer-sand", "Delays", `exit ${secs(ex.away ?? 0)} · entry ${secs(h.delays.entry)} · alarm ${secs(h.delays.trigger_time)}`,
      `Exit delay: away ${secs(ex.away ?? 0)}, vacation ${secs(ex.vacation ?? 0)}, night ${secs(ex.night ?? 0)}.`),
    chip("weather-night", "Night", h.night.at ? `${esc(h.night.at)} → ${esc(h.night.wake_at || "?")}` : `<span class="muted">by hand</span>`,
      `Night mode arms at this time if someone's home, and disarms in the morning. Messages in ${SETUP.zones.find((z) => z.key === h.night.zone)?.name || h.night.zone}; the night alarm rings ${secs(h.night.sirens_for)}, in the zones with night: full, once.`),
    chip("door", "Entry", zn(h.entry_zone), "Its speakers greet whoever came in and its sirens chime during the countdown."),
    h.garden ? chip("tree", "Garden", `${zn(h.garden.zone)}${h.garden.light ? ` · ${entityName(h.garden.light)}` : ""}`,
      `A person confirmed there while armed: a spoken warning, the alarm sound after ${secs(h.garden.level2_after)}, the full alarm after ${secs(h.garden.alarm_after)}.`) : "",
    chip("brain", "Vision model", h.vision ? `${esc(h.vision.provider)} · ${esc(h.vision.fast[0] || "?")} / ${esc(h.vision.strong[0] || "?")}` : `<span class="muted">none: sensors trust or record</span>`,
      h.vision ? `Fast (first opinion): ${h.vision.fast.join(", ")}. Strong (double checks, alarm checks, summaries): ${h.vision.strong.join(", ")}.` : ""),
    chip("bell-ring-outline", "Notifications", `${h.notify} phone target${h.notify > 1 ? "s" : ""}${h.whatsapp ? waSetup(h.whatsapp) : ""}`,
      h.whatsapp ? `WhatsApp: ${h.whatsapp.alert} alert group(s), ${h.whatsapp.visitor} visitor chat(s)${h.whatsapp.test ? ", a test chat" : ""}.` : ""),
    chip("cloud-upload-outline", "Off-site copies", h.drive ? "Google Drive" : `<span class="muted">none</span>`, "During an incident or a visit, the capture goes to Drive."),
    chip("lock", "Codes", h.codes.map((c) => esc(c.name) + (c.google ? " (Google)" : c.visitor ? " (visitor)" : "")).join(", ") || `<span class="muted">none</span>`,
      "A resident's code disarms; a visitor's starts a visit; Google's only works through Google Assistant."),
    h.vacation.length ? chip("beach", "Presence simulation", h.vacation.map(esc).join(", "), "Scenarios run while on vacation.") : "",
  ];
  $("setup-house").innerHTML = `<div class="house">${chips.join("")}</div>`;
}

const NIGHT_WORDS = { full: "Night: sirens and checks", check: "Night: checks only", off: "Night: off (someone sleeps here)" };
const ROLE_WORDS = { entry: ["door", "Entry"], night: ["weather-night", "Night messages"], garden: ["tree", "Garden watch"] };
const SIREN_KIND = { zigbee: "Zigbee siren", siren: "siren", speaker: "speaker: alarm sound" };
const SENSOR_CHECK = { llm: "model check", trust: "trusted", record: "record", "": "" };
function zoneCard(z, mode) {
  const rows = (title, icon, items) => items.length ? `<div class="zsec"><div class="zsec-h muted small">${ic(icon)} ${title}</div>${items.join("")}</div>` : "";
  const row = (x, name, tags, fx) => `<div class="zrow">${stateDot(x, tags.includes("contact") ? "contact" : "")}<span class="zname">${name}</span>${tags.filter((t) => t !== "contact").map((t) => `<span class="tag">${t}</span>`).join("")}<span class="grow"></span>${fx}</div>`;
  const cam = z.camera;
  const camFx = [cam?.check ? `<span class="tag">checks</span>` : "", cam?.summary ? `<span class="tag">summaries</span>` : "",
    cam?.capture ? `<span class="tag">capture</span>` : ""].join("");  // vigie.yaml's flags
  const camRows = !cam ? [] : [
    row(cam, entityName(cam), [], camFx),
    cam.ping ? row(cam.ping, entityName(cam.ping), ["ping"], "") : "",
    cam.privacy ? row(cam.privacy, entityName(cam.privacy), ["privacy"], `<span class="pill sm fx">${cam.privacy.state === "on" ? "private now" : "open now"}</span>`) : "",
  ].filter(Boolean);
  const contactFx = (c) => effectPill(c.effects[mode], c.effects[mode] === "countdown" ? ` ${secs(SETUP.house.delays.entry)}` : "");
  return `<div class="card zcard" data-zone="${esc(z.key)}">
    <h3>${ic(z.icon) || ic("home")} ${esc(z.name)}<span class="grow"></span>
      ${z.roles.map((r) => `<span class="pill sm info">${ic(ROLE_WORDS[r][0])} ${ROLE_WORDS[r][1]}</span>`).join("")}</h3>
    <div class="muted small znight">${esc(NIGHT_WORDS[z.night] || z.night)}${z.area !== z.key ? ` · area ${esc(z.area)}` : ""}</div>
    ${rows("Camera", "cctv", camRows)}
    ${rows("Doors & windows", "door", z.contacts.map((c) => row(c, entityName(c, c.label), [...(c.main ? ["main door"] : []), "contact"], contactFx(c))))}
    ${rows("Presence sensors", "walk", z.sensors.map((s) => row(s, entityName(s), [s.kind, SENSOR_CHECK[s.check]].filter(Boolean), effectPill(s.effects[mode]))))}
    ${rows("Sirens", "alarm-light", z.sirens.map((s) => row(s, entityName(s), [SIREN_KIND[s.kind] || s.kind], effectPill(s.effects[mode]))))}
    ${rows("Speakers", "account-voice", z.speakers.map((s) => row(s, entityName(s), [`${Math.round(s.volume * 100)} %`], "")))}
    ${!cam && !z.contacts.length && !z.sensors.length && !z.sirens.length && !z.speakers.length ? `<div class="muted small">Nothing in this zone.</div>` : ""}
  </div>`;
}
function renderSetup() {
  if (!SETUP) return;
  const st = S?.alarm?.state;  // until a mode is picked: the alarm's own, away when disarmed
  const mode = setupMode || (st === "armed_night" || st === "armed_home" ? "night" : st === "pending" ? "countdown" : "away");
  document.querySelectorAll("#setup-mode [data-mode]").forEach((b) => b.setAttribute("aria-checked", b.dataset.mode === mode));
  $("setup-mode-help").textContent = MODE_HELP[mode]();
  renderHealth(SETUP.issues);
  renderHouse(SETUP.house);
  $("setup-zones").innerHTML = SETUP.zones.map((z) => zoneCard(z, mode)).join("");
  keepTip();
}
document.querySelectorAll("#setup-mode [data-mode]").forEach((b) => b.onclick = () => { setupMode = b.dataset.mode; renderSetup(); });
if (VIEW === "tools") showTab(location.hash.slice(1));
