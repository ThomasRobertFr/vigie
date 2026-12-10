// ---- The camera cards (and the zones without a camera). Nothing waits for a picture: a card is drawn at once;
// an <img> is added with the picture's (signed) URL and the browser loads it on top of the last picture that
// finished loading (the view's background), so switching events never blinks or lags. Signing a /media path is a
// tiny websocket call, cached for an hour and started ahead for the neighbouring events (and a hovered marker's).
let camTimer = 0;
function scheduleCams() { clearTimeout(camTimer); camTimer = setTimeout(() => S && renderCams(), 30); }
const lastLoaded = {};  // room -> the last picture that finished loading: the backdrop while the next one loads
document.addEventListener("load", (ev) => {
  const el = ev.target;
  if (el.matches?.(".cam .view > img")) lastLoaded[el.closest(".cam").dataset.room] = el.currentSrc || el.src;
}, true);

// The camera's network: its icon and a dot, green while it answers pings, red while not (lost: Vigie alerted it
// unreachable while armed; the card glows red too).
function camChip(c, lost) {
  if (!c.ping) return "";
  const up = c.ping.state === "on";
  const tip = up ? "" : ` data-tipid="cam-${esc(c.room)}" data-tip="${esc(`No answer since ${when(c.ping.since)}`)}"`;
  return `<span class="grp link" data-camdev="${esc(c.image)}"${tip}>${ic("cctv")}<span class="dot ${up ? "ok" : "bad"}"></span></span>`;
}

// A zone's sirens (vigie.yaml zones.<room>.sirens): a loudspeaker icon and a dot per siren with an entity of
// its own (e.g. a Zigbee siren, a siren.*), for its availability (green reachable, red not; it glows like a door's: orange
// for 5 min after Vigie alerted it unreachable, red while it still is), then a speaker icon and a dot per speaker
// that plays the alarm sound (the camera speakers: red while HA has it unavailable).
function sirenChip(c) {  // every siren of the zone after one loudspeaker icon: its own (e.g. a Zigbee siren, siren.*) first, then its speakers
  const zone = roomName(c.room);
  const dot = (s, i) => {
    const down = s.state === "unavailable" || s.state === "missing";
    const lost = !!s.key && (S.engine.sirens_lost || []).includes(s.key), inc = s.key ? recentOf("sirens", s.key) : [];
    const glow = inc.length ? ` incident${lost ? " lostnow" : ""}` : "";
    const what = s.kind === "speaker" ? `${zone} speaker · alarm sound` : `${zone} siren${i ? ` ${i + 1}` : ""}`;  // HA's names don't say the room
    const tip = `${what}${down ? ` · unreachable since ${when(s.since)}` : ""}`;
    return `<span class="dot ${down ? "bad" : "ok"}${glow}" data-tipid="siren-${esc(s.entity)}" data-tip="${esc(tip)}"></span>`;
  };
  const list = c.sirens || [], own = list.filter((s) => s.kind !== "speaker"), spk = list.filter((s) => s.kind === "speaker");
  return list.length ? `<span class="grp">${ic("bullhorn")}${[...own.map(dot), ...spk.map((s) => dot(s, 0))].join("")}</span>` : "";
}
const cardOf = (room) => S.cameras.find((c) => c.room === room) || (S.zones || []).find((z) => z.room === room);
const zoneOnly = (room) => !S.cameras.some((c) => c.room === room);  // a zone without a camera

function detection(c) {
  if (!c.person) return null;
  const st = c.person.state;
  if (st === "on") return ["warn", "detecting"];
  return st === "off" || st === "unavailable" || st === "unknown" ? null : ["", st];
}

function liveMarker(c, priv) {
  // The red "live" dot doubles as the privacy switch: grey while the camera is private.
  if (!priv) return `<span class="live"></span>`;
  const on = priv === "active";  // clicking makes it private when active
  return `<button class="live ${priv === "private" ? "private" : ""}" data-priv="${c.room}" data-on="${on}"></button>`;
}

function livePills(det, pres, stale) {  // what the camera is detecting now (`stale`: a captured camera whose pushes stopped)
  const out = [];
  if (stale) out.push(`<span class="evpill warn">not answering</span>`);
  if (det) out.push(`<span class="evpill ${det[0]}">${esc(det[1])}</span>`);
  if (pres) out.push(`<span class="evpill bad">presence confirmed</span>`);
  return out.length ? `<span class="evpills">${out.join("")}</span>` : "";
}
function doorDot(d) {
  // Green: closed, yellow: open (click: mark closed, its closed packet was lost), red: unavailable,
  // grey: bypassed (the alarm ignores it, whatever its state).
  const open = d.state === "on", byp = isBypassed(d), cls = byp ? "" : open ? "warn" : d.state === "off" ? "ok" : "bad";
  const trig = contactTrigger(d), inc = recentOf("contacts", d.entity);
  const glow = inc.length ? " incident" : trig ? " armed" : "";
  const tip = `${esc(d.label)} · ${open ? "open" : d.state === "off" ? "closed" : esc(d.state)} since ${esc(when(d.since))}${byp ? " · bypassed" : ""}`;
  const attrs = `data-tipid="${esc(d.entity)}" data-tip="${esc(tip)}"`;
  return open ? `<button class="dot ${cls}${glow}" data-closed="${esc(d.entity)}" ${attrs}></button>` : `<span class="dot ${cls}${glow}" ${attrs}></span>`;
}

function presign(hist, idx) {
  // Sign (not draw) the pictures of the events around the one shown, so ◀ ▶ and a click on the timeline find them ready.
  for (const i of [idx - 2, idx - 1, idx, idx + 1, idx + 2]) {
    const ev = i >= 1 ? hist[i - 1] : null;
    if (ev) { const { files, def } = evFiles(ev); signedNow(files[def], false); }
  }
}

const cardCache = {}, tlCache = {};  // room -> the HTML last drawn: the card (its timeline aside), its timeline
function paintCards(rooms, htmls, tls) {
  // Replace only the cards whose markup changed: untouched cards keep their <img> (no reload, no flash). When only
  // the timeline changed (the period being dragged, the clock), only the timeline is replaced.
  const box = $("cams"), full = (i) => htmls[i].replace("<!--TL-->", tls[i]);
  const same = box.children.length === rooms.length && rooms.every((r, i) => box.children[i].dataset.room === r);
  if (!same) { box.innerHTML = rooms.map((_, i) => full(i)).join(""); rooms.forEach((r, i) => { cardCache[r] = htmls[i]; tlCache[r] = tls[i]; }); return; }
  rooms.forEach((r, i) => {
    if (cardCache[r] === htmls[i]) {
      if (tlCache[r] === tls[i]) return;
      tlCache[r] = tls[i];
      const old = box.children[i].querySelector(":scope > .tlb");
      if (old) { old.outerHTML = tls[i]; return; }
    }
    cardCache[r] = htmls[i]; tlCache[r] = tls[i];
    const tpl = document.createElement("template");
    tpl.innerHTML = full(i);
    box.children[i].replaceWith(tpl.content.firstElementChild);
  });
}

function renderCams() {
  renderPeriod();
  ensureMotion();
  playButtons();
  const cams = [...S.cameras].sort((a, b) => camRank(a.room) - camRank(b.room));
  const tls = [];
  const htmls = cams.map((c) => {
    const hist = [...(c.history || [])].reverse();  // newest first
    const v = view[c.room] || (view[c.room] = { t: 0, img: 0 });
    let idx = v.t ? hist.findIndex((h) => h.t === v.t) + 1 : 0;
    if (v.t && idx === 0) { v.t = 0; idx = 0; }
    if (v.t) v.cap = null;  // an event was picked (timeline, journal): it replaces the capture
    const ev = idx ? hist[idx - 1] : null;
    tls.push(timelineHtml(c, hist, ev ? ev.t : 0));
    let img = "", strip = "", tag = "", waiting = false;  // tag: html; waiting: the picture is being signed
    let privLive = false, stale = false;  // live: privacy mode (no image at all); the capture's pushes stopped (dimmed)
    const capW = v.cap ? capWin(c.room, v.cap.at) : null, capL = capW ? capW.L : null;  // browsing the capture: its window
    let capPill = "", capNoImg = "";
    if (v.cap) {
      if (!capL) waiting = true;
      else if (!capL.length) capNoImg = "no image kept around this time";
      else {
        v.cap.i = capNearest(capL, v.cap.at);  // from its time, never a stale index: the window may have been replaced
        const x = capL[v.cap.i];
        img = signedNow(x.path); waiting = !img;
        for (const j of [v.cap.i - 2, v.cap.i - 1, v.cap.i + 1, v.cap.i + 2]) if (capL[j]) signedNow(capL[j].path, false);
        tag = esc(when(x.t));
        capPill = `<span class="evpills"><span class="evpill st-trace">${ic("filmstrip")} Capture</span></span>`;
      }
    } else if (!ev) {
      if (isPrivate(c)) privLive = true;
      else {
        const L = liveSrc(c.room, imgTick);  // Vigie's latest image of the camera (HD in the viewer)
        stale = !!c.images?.captured && liveStale(c.room);
        if (L.src) { img = LIVE_IMG; tag = `<span class="liveago"></span>`; }  // filled in place by paintLive
        else waiting = !L.none && !stale;
      }
    } else {
      const { files, def } = evFiles(ev);
      const pick = Math.min(v.img ?? 0, Math.max(0, files.length - 1));
      const sel = v.imgSet ? pick : def;
      img = files.length ? signedNow(files[sel]) : ""; waiting = files.length > 0 && !img;
      tag = esc(when(ev.t));
    }
    if (!v.cap) presign(hist, idx);
    const lost = S.engine.lost.includes(c.room);
    const det = detection(c);
    const pres = c.presence && c.presence.state === "on";
    const priv = c.privacy ? (isPrivate(c) ? "private" : "active") : null;
    const doors = S.contacts.filter((d) => d.area === c.room);
    const camTrig = cameraTrigger(c), camInc = recentOf("cameras", c.room);
    const camGlow = camInc.length ? ` incident${lost ? " lostnow" : ""}` : camTrig ? " armed" : "";
    const prev = img === LIVE_IMG || privLive ? null : lastLoaded[c.room];  // live: paintLive sets it
    return `<div class="card cam${camGlow}" data-room="${c.room}">
      <h3><span class="emo">${roomIcon(c.room, "camera-outline")}</span><span class="name">${esc(roomName(c.room))}</span>
<span class="status">${camChip(c, lost)}${sirenChip(c)}${doors.length ? `<span class="grp">${ic("door")}<span class="doors">${doors.map(doorDot).join("")}</span></span>` : ""}</span></h3>
      <div class="cambox"><div class="view${stale ? " stale" : ""}"${prev ? ` style="background-image:url('${esc(prev)}')"` : ""}>${privLive ? `<div class="noimg private">${ic("eye-off-outline")}</div>` : img === LIVE_IMG ? `<img class="liveimg" alt="">` : img ? `<img src="${esc(img)}" alt="" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'noimg',textContent:'image not available (deleted or not saved)'}))">` : waiting ? `<div class="noimg ghost"></div>` : `<div class="noimg">${capNoImg || (ev ? "no image for this event" : "no live image")}</div>`}
        <span class="tag">${ev || v.cap ? tag : `${liveMarker(c, priv)} ${tag}`}</span>
        ${v.cap ? capPill : ev ? evPill(ev) : livePills(det, pres, stale)}
        ${v.cap ? `<button class="step prev" data-nav="${c.room}" data-dir="1" ${!capL || !capL.length ? "disabled" : ""}>${ic("chevron-left")}</button>
        <button class="step next" data-nav="${c.room}" data-dir="-1" ${!capL || !capL.length ? "disabled" : ""}>${ic("chevron-right")}</button>`
        : `<button class="step prev" data-nav="${c.room}" data-dir="1" ${idx >= hist.length && !(STEP_ALL && c.capture) ? "disabled" : ""}>${ic("chevron-left")}</button>
        <button class="step next" data-nav="${c.room}" data-dir="-1" ${idx === 0 ? "disabled" : ""}>${ic("chevron-right")}</button>`}
        ${idx || v.cap ? `<button class="tolive" data-nav="${c.room}" data-dir="live" aria-label="back to live">${ic("broadcast")}</button>` : ""}</div>
      </div>
      <!--TL-->
    </div>`;
  });
  // the zones without a camera: heading (doors, sirens), the selected event in words, the timeline
  const zones = [...(S.zones || [])].sort((a, b) => camRank(a.room) - camRank(b.room));
  for (const z of zones) {
    const hist = [...(z.history || [])].reverse();
    const v = viewOf(z.room), ev = v.t ? hist.find((h) => h.t === v.t) : null;
    if (v.t && !ev) v.t = 0;
    tls.push(timelineHtml({ ...z, capture: false }, hist, ev ? ev.t : 0));
    const doors = S.contacts.filter((d) => d.area === z.room);
    htmls.push(`<div class="card cam zone" data-room="${z.room}">
      <h3><span class="emo">${roomIcon(z.room)}</span><span class="name">${esc(roomName(z.room))}</span>
<span class="status">${sirenChip(z)}${doors.length ? `<span class="grp">${ic("door")}<span class="doors">${doors.map(doorDot).join("")}</span></span>` : ""}</span></h3>
      <div class="zonebox">${ev ? tlTip(ev) : "No camera in this zone: its doors and events below."}</div>
      <!--TL-->
    </div>`);
  }
  paintCards([...cams, ...zones].map((c) => c.room), htmls, tls);
  for (const c of cams) paintLive(c.room, false);
  pzCards();  // a zoomed card's picture (pinchzoom.js): its zoom again after a redraw
  tickAgo();
  followZoom();
  keepTip();
}

