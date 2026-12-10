// ---- Tests (Vigie tools): what a user checks before relying on the alarm, by question: the rehearsal (the whole
// chain), can I hear it (a row per zone), will I be told (phone, WhatsApp), do the cameras see (a row per camera),
// then Advanced, folded (simulations, any message, summaries, replays, privacy). Rows and buttons for what this
// vigie.yaml doesn't configure (no vision model, Drive or garden) are left out.
function showFeatures(c) {
  const need = { "needs-llm": c.llm, "needs-drive": c.drive, "needs-garden": c.garden };
  document.querySelectorAll(".needs-llm, .needs-drive, .needs-garden").forEach((el) => {
    el.hidden = Object.keys(need).some((k) => el.classList.contains(k) && !need[k]);
  });
}
function renderDrill() {  // at each poll
  renderTestResults();
  renderCapResult();
  $("t-drill-stop").hidden = !S.drill;
  $("t-drill-go").disabled = !!S.drill || S.alarm?.state !== "disarmed";
  $("t-drill-cost").hidden = $("t-drill-cheap").checked || !S.config?.llm;
  $("t-drill-state").textContent = S.drill ? `running, ends at ${new Date(S.drill.until * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`
    : S.alarm?.state !== "disarmed" ? "Available once the alarm is disarmed." : "";
}

const risk = (txt) => ` <span class="risk">${esc(txt)}</span>`;
const trow = (name, acts, extra = "") => `<div class="trow"><span class="tname">${name}${extra}</span><span class="trow-acts">${acts.join("")}</span></div>`;
// a button for the generic [data-svc] handler (clicks.js): `label` names it in the toasts
const svcBtn = (svc, data, icon, text, { ask = "", label = "" } = {}) => `<button data-svc="${svc}"${data ? ` data-data='${esc(JSON.stringify(data))}'` : ""}`
  + `${ask ? ` data-confirm="${esc(ask)}"` : ""}${label ? ` data-label="${esc(label)}"` : ""}>${ic(icon)} ${esc(text)}</button>`;

// Can I hear it: a row per zone, in vigie.yaml's order (the Setup tab's): its chimes, its voice, the garden warning
// (outdoors zone), its alarm sound. test_sounds' targets (core/service_options.py).
function hearRows() {
  const OUT = " It is heard OUTDOORS (neighbours, street).", zs = S.zone_info || [];
  const gardenSpk = (S.tests?.speakers || []).includes("garden"), gz = zs.find((z) => z.outdoors);
  const snd = (target, icon, text, label, ask) => svcBtn("test_sounds", { targets: [target] }, icon, text, { ask, label });
  const rows = zs.map((z) => {
    const out = z.outdoors ? OUT : "", acts = [];
    z.chimes.forEach((k, i) => { const n = `chime${z.chimes.length > 1 ? ` ${i + 1}` : ""}`;
      acts.push(snd(`chime_${k}`, "bell-ring", n[0].toUpperCase() + n.slice(1), `${z.name} ${n}`, `Play the chime (1 s, low) in ${z.name}?${out}`)); });
    if (z.say) acts.push(snd(`say_${z.key}`, "account-voice", "Voice", `${z.name} voice`, `Play a test message on the ${z.name} speaker?${out}`));
    if (z.outdoors && gardenSpk) acts.push(snd("say_garden", "tree", "Garden warning", "Garden warning", `Play the garden warning on the ${z.name} camera?${OUT}`));
    if (z.alarm) acts.push(snd(`alarm_${z.key}`, "alarm-light", "Alarm sound", `${z.name} alarm sound`,
      `Play 10 s of the camera alarm sound (loud or quiet, as set in Settings) on the ${z.name} camera?${out}`));
    return acts.length ? trow(esc(z.name), acts, z.outdoors ? risk("outdoors") : "") : "";
  });
  if (gardenSpk && !gz) rows.push(trow("Garden", [snd("say_garden", "tree", "Garden warning", "Garden warning", `Play the garden warning?${OUT}`)], risk("outdoors")));
  return rows.join("") || `<div class="trow muted small">No siren or speaker in vigie.yaml.</div>`;
}

// Do the cameras see: a row per camera (the cards' order) with its AI check and its capture, then all of them.
function camRows() {
  const C = S.config || {}, cams = [...S.cameras].sort((a, b) => camRank(a.room) - camRank(b.room));
  const rows = cams.map((c) => {
    const n = roomName(c.room), acts = [];
    if (C.llm) acts.push(svcBtn("person_check", { room: c.room }, "account-search-outline", "Ask the AI", { label: `AI check ${n}` }));
    if (c.capture) acts.push(svcBtn("capture_test", { seconds: 60, rooms: [c.room] }, "filmstrip", "Test capture", { label: `Test capture ${n}` }));
    return acts.length ? trow(esc(n), [`<span class="tres" id="tres-${c.room}"></span><span class="tres" id="tcap-${c.room}"></span>`, ...acts]) : "";
  });
  const all = [];
  if (C.llm) all.push(svcBtn("check_cameras", null, "camera-outline", "Ask the AI", { label: "AI check, all cameras" }));
  if (C.llm && C.garden) all.push(svcBtn("garden_check", null, "tree", "Garden check", { label: "Garden check" }));
  if (cams.some((c) => c.capture)) all.push(svcBtn("capture_test", { seconds: 60 }, "filmstrip", "Test capture", { label: "Test capture, all cameras" }));
  if (all.length) rows.push(trow("All cameras", [`<span class="tres" id="tcap-all"></span>`, ...all]));
  return rows.join("") || `<div class="trow muted small">No camera in vigie.yaml.</div>`;
}

// The result of an AI check asked from here (a camera's row, all cameras, the garden check): the services answer
// nothing, the result lands in the camera's history. From the click, each poll looks there for the camera's
// first check after it: "checking…", then its verdict and a "Last result" button opening it in the viewer.
const asked = {};  // room -> {t: when asked, ev: the result once found}
function askedCheck(rooms) { const t = Date.now() / 1000 - 2; rooms.forEach((r) => { asked[r] = { t }; }); renderTestResults(); }
const isCheck = (ev) => ev.verdict || ev.error || ["llm", "check", "garden"].includes(ev.mode);
function renderTestResults() {
  for (const [room, a] of Object.entries(asked)) {
    const el = $(`tres-${room}`);
    if (!el) continue;
    const ev = (S.cameras.find((c) => c.room === room)?.history || []).find((e) => e.t >= a.t && isCheck(e));
    if (ev && !ev.pending) a.ev = ev;
    const v = a.ev?.verdict, word = !a.ev ? "" : v ? (v.human ? "person" : "nobody") : a.ev.error ? "failed" : "no answer";
    const html = a.ev ? `<span class="pill fx${word === "person" ? " bad" : word === "nobody" ? "" : " quiet"}">${esc(word)}</span>`
      + `<button data-tres="${esc(room)}">${ic("image-multiple-outline")} Last result</button>`
      : `<span class="muted small">checking…</span>`;
    if (el.dataset.k !== html) { el.innerHTML = html; el.dataset.k = html; }
  }
}
// A test capture asked from here: S.capture is the running one (a test incident); once it is gone, its last
// counts are the result ("not started" if none showed up within 30 s, e.g. another capture was running).
let capAsk = null;  // {slot, t, seen: the last state of its capture}
function renderCapResult() {
  if (!capAsk) return;
  const el = $(capAsk.slot), c = S.capture, now = Date.now() / 1000;
  if (!el) return;
  const mine = c && c.incident && c.test && c.started >= capAsk.t - 5;
  if (mine) capAsk.seen = c;
  const n = capAsk.seen ? captureCounts(capAsk.seen) : null;
  const left = mine ? Math.max(0, Math.round(capAsk.seconds + 1 - (now - c.started))) : 0;
  const html = mine ? `<span class="muted small">capturing… ${n[0]} images${n[1] ? `, ${n[1]} failed` : ""} · ${left} s left</span>`
    : n ? `<span class="pill fx${n[1] && !n[0] ? " bad" : ""}">${n[0]} images${n[1] ? `, ${n[1]} failed` : ""}</span><span class="muted small">sent to Drive</span>`
      + `<button data-tcapres="1">${ic("filmstrip")} Last result</button>`
    : now - capAsk.t < 30 ? `<span class="muted small">starting…</span>` : `<span class="pill fx bad">not started: see the journal</span>`;
  if (el.dataset.k !== html) { el.innerHTML = html; el.dataset.k = html; }
}
$("t-cams").addEventListener("click", (ev) => {
  const b = ev.target.closest("button");
  if (!b) return;
  if (b.dataset.tres) { ev.stopPropagation(); openEvent(b.dataset.tres, asked[b.dataset.tres].ev); return; }
  if (b.dataset.tcapres && capAsk?.seen) {  // the viewer on the test's first image (← → through the rest)
    ev.stopPropagation();
    const room = capAsk.seen.rooms[0], at = capAsk.seen.started;
    loadCapImages(room, at, "z:" + room).then((W) => { if (W.L.length) openCapture(room, { at, i: capNearest(W.L, at) }); });
    return;
  }
  const svc = b.dataset.svc, cams = (S?.cameras || []).map((c) => c.room);
  // (capture phase: before the generic handler in clicks.js, which then calls the service)
  if (svc === "person_check") askedCheck([JSON.parse(b.dataset.data).room]);
  else if (svc === "check_cameras") {
    if (!confirm("Ask the strong model to check every camera now (one AI call per camera)?")) { ev.stopPropagation(); return; }
    askedCheck(cams);
  }
  else if (svc === "capture_test") {
    if (capAsk) { const old = $(capAsk.slot); if (old) { old.innerHTML = ""; old.dataset.k = ""; } }
    const r = JSON.parse(b.dataset.data).rooms;
    capAsk = { slot: r ? `tcap-${r[0]}` : "tcap-all", t: Date.now() / 1000, seen: null, seconds: JSON.parse(b.dataset.data).seconds || 60 };
    renderCapResult();
  }
  else if (svc === "garden_check") askedCheck((S?.cameras || []).filter((c) => c.garden).map((c) => c.room));
}, true);

let filled = false;
function fillSelects() {
  if (filled || !S) return;
  filled = true;
  $("p-live").dataset.tip = `Live: the last ${tlHours()} h`; $("p-live").setAttribute("aria-label", $("p-live").dataset.tip);
  $("t-hear").innerHTML = hearRows();
  $("t-cams").innerHTML = camRows();
  // simulate: garden scenarios only with a garden; a room picker only for the scenarios that take one
  // (a camera's zone, or a siren's key for siren_lost / siren_back: core/service_options.py)
  if (!S.config?.garden) [...$("t-scn").options].filter((o) => o.value.startsWith("garden_")).forEach((o) => o.remove());
  const camOpts = S.cameras.map((c) => `<option value="${c.room}">${esc(roomName(c.room))}</option>`).join("");
  const sirenOpts = (S.zone_info || []).flatMap((z) => z.chimes.map((k, i) =>
    `<option value="${esc(k)}">${esc(`${z.name} siren${i ? ` ${i + 1}` : ""}`)}</option>`)).join("");
  const scnRoom = () => {
    const v = $("t-scn").value, siren = ["siren_lost", "siren_back"].includes(v);
    $("t-scn-room").innerHTML = siren ? sirenOpts : camOpts;
    $("t-scn-room").hidden = !siren && !["camera_lost", "camera_back", "person_detected", "human_seen"].includes(v);
  };
  $("t-scn").onchange = scnRoom;
  scnRoom();
  const T = S.tests || { messages: {}, speakers: [], notifications: {} };
  $("t-msg").innerHTML = Object.entries(T.messages).map(([k, txt]) => `<option value="${esc(k)}" title="${esc(txt)}">${esc(txt.length > 48 ? txt.slice(0, 47) + "…" : txt)}</option>`).join("");
  $("t-msg-spk").innerHTML = T.speakers.map((k) => `<option value="${esc(k)}">${esc(k === "garden" ? "garden (outdoors)" : roomName(k))}</option>`).join("");
  $("t-notif").innerHTML = Object.entries(T.notifications).map(([k, txt]) => `<option value="${esc(k)}">${esc(txt)}</option>`).join("");
}

$("t-sim").onclick = () => {
  const room = $("t-scn-room").hidden ? undefined : $("t-scn-room").value;
  if (!confirm(`Simulate "${$("t-scn").selectedOptions[0].text}"${room ? ` (${$("t-scn-room").selectedOptions[0].text})` : ""}? The engine reacts as to the real thing (alarm: ${S?.alarm?.state}).`)) return;
  run("Simulation", () => svc("simulate", { scenario: $("t-scn").value, ...(room ? { room } : {}) }));
};
$("t-msg-go").onclick = () => {
  const key = $("t-msg").value, spk = $("t-msg-spk").value, volume = +$("t-msg-vol").value;
  if (spk === "garden" && !confirm("Play it on the garden camera? It is heard OUTDOORS (neighbours, street).")) return;
  run(`Message on ${$("t-msg-spk").selectedOptions[0].text}`, () => svc("test_message", { message: key, speaker: spk, volume }));
};
$("t-notif-go").onclick = () => {
  const kind = $("t-notif").value;
  if (!confirm(`Send the test notification "${$("t-notif").selectedOptions[0].text}" to your phone? Alarm ones ring on the alarm channel.`)) return;
  run("Test notification", () => svc("test_notification", { kind }));
};
$("t-drill-cheap").onchange = () => { if (S) renderDrill(); };
$("t-drill-go").onclick = () => {
  const cheap = $("t-drill-cheap").checked;
  if (!confirm(`Start a 3-minute alarm rehearsal? The cameras open (they move), the AI checks every camera (at once, then 10 s, 15 s, 30 s… after the last person seen) and makes summaries${cheap ? " with the cheaper models" : " (about $0.25)"}, you get 🧪 notifications, and what the neighbours would get goes to your WhatsApp test chat. No siren, voice, blind or light. Anything real (arming, disarming, leaving home) stops it at once.`)) return;
  run("Rehearsal", () => svc("drill", { action: "start", minutes: 3, cheap }));
};
$("t-drill-stop").onclick = () => run("Rehearsal stopped", () => svc("drill", { action: "stop" }));
$("t-wa-test").onclick = () => run("WhatsApp test (my chat)", () => svc("whatsapp_test", { chat: "test" }));
$("t-wa-replay").onclick = () => {
  const session = $("t-wa-sess").value;
  if (!confirm(session ? "Replay what the alert groups would have got from this alarm, to your own WhatsApp chat?"
    : "No alarm yet: a live run (start message, an AI summary of the last 15 min, the disarm message) to your own WhatsApp chat?")) return;
  run("WhatsApp replay", () => svc("whatsapp_simulate", session ? { session } : {}));
};
