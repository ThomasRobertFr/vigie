// ---- The capture on the cards: its images browsed from a moment (a click on a timeline, ◀ ▶), the cursors
// (synced or not) and the film (▶).
// The capture: an image of each camera every capture.every s, all the time; after retention.full one HD frame per
// thin_every, after thin_until only what events point to. One band per stretch of images on the camera's timeline; a click
// browses its images from that moment (◀ ▶), fetched as a window around it and again past either end.
const capImgs = {};  // key (the room for its card, "z:" + room for the viewer) -> {L: [{t, path, hd}], since, until}
function loadCapImages(room, at, key = room) {
  return ws({ type: "vigie/capture_images", room, at })
    .then((r) => {
      let L = r.images || [];
      if (HD_ONLY && L.some((x) => x.hd)) L = L.filter((x) => x.hd);  // a camera without HD frames keeps its images
      return (capImgs[key] = { L, since: r.since, until: r.until });
    })
    .catch(() => (capImgs[key] = capImgs[key] || { L: [], since: at, until: at }));
}
function capWin(key, at) {  // the window if it holds `at`
  const W = capImgs[key];
  return W && at >= W.since && at <= W.until ? W : null;
}
async function capStep(key, room, cur, d) {
  // The capture image d steps (+1 newer, -1 older) from cur ({at, i}) in window `key`, fetching the next window past
  // an end: {at, i} of the image, or null (none further).
  const W = capWin(key, cur.at);
  if (!W || !W.L.length) return null;
  const i = cur.i + d;
  if (i >= 0 && i < W.L.length) return { at: W.L[i].t, i };
  const edge = d < 0 ? W.L[0].t : W.L[W.L.length - 1].t;
  const W2 = await loadCapImages(room, d < 0 ? edge - 0.001 : edge + 0.001, key);
  const j = d < 0 ? W2.L.findLastIndex((x) => x.t < edge) : W2.L.findIndex((x) => x.t > edge);
  return j >= 0 ? { at: W2.L[j].t, i: j } : null;
}
function capNearest(L, at) {
  let best = 0;
  L.forEach((x, i) => { if (Math.abs(x.t - at) < Math.abs(L[best].t - at)) best = i; });
  return best;
}

// ---- Cursors: synced (the header's align button, remembered), a moment picked on one card's timeline (a click,
// a motion key point, an event, ◀ ▶, back to live) is shown on every camera the capture takes; else on that card.
// lastRoom: the card last acted on, the one ▶ plays when not synced.
let SYNC = false, lastRoom = null;
try { SYNC = localStorage.getItem("vigie_sync") === "1"; } catch (_) {}
const capRooms = () => (S?.cameras || []).filter((c) => c.capture).map((c) => c.room);
function capShow(room, at) {  // the card on the capture's image at `at` (its window fetched when needed)
  const v = viewOf(room);
  v.t = 0; v.img = 0; v.imgSet = false; v.cap = { at, i: -1 };
  return capWin(room, at) ? Promise.resolve() : loadCapImages(room, at);
}
function toLive(room) { const v = viewOf(room); v.t = 0; v.cap = null; v.img = 0; v.imgSet = false; }
function cursorOf(room) {  // the moment a card shows (null: live)
  const v = view[room];
  return !v ? null : v.cap ? v.cap.at : v.t || null;
}
function followers(room) { return SYNC ? capRooms().filter((r) => r !== room) : []; }
function capGoto(room, at) {  // a moment picked on a card: that card and, synced, the others
  lastRoom = room;
  const rooms = [room, ...followers(room)];
  if (PLAY.on) { PLAY.at = at; PLAY.rooms = SYNC ? capRooms() : [room]; }
  const all = rooms.map((r) => capShow(r, at));
  renderCams();
  Promise.all(all).then(() => renderCams());
}
function syncOthers(room) {  // after a card moved on its own (an event, ◀ ▶, live): the others follow, synced
  lastRoom = room;
  const at = cursorOf(room), rest = followers(room);
  if (!rest.length) return;
  if (at == null) { rest.forEach(toLive); renderCams(); return; }
  Promise.all(rest.map((r) => capShow(r, at))).then(() => renderCams());
  renderCams();
}
function setSync(on) {
  SYNC = on;
  try { localStorage.setItem("vigie_sync", on ? "1" : "0"); } catch (_) {}
  $("tl-sync").classList.toggle("on", on);
  if (on && lastRoom) syncOthers(lastRoom);  // everyone on the last card's moment
  if (PLAY.on) PLAY.rooms = on ? capRooms() : [lastRoom].filter(Boolean);
  playButtons();
}

// ---- Play: the capture as a film, at `speed` × real time, on the synced cameras or the last card. A playhead
// advances every 250 ms; each card steps to its last image at or before it, only once that image is signed and
// loaded (else it holds the one shown). The next ±15 min window is fetched 5 min before the end of the current
// one (at high speeds, 3 s of real time before); a stretch without images (hatched) is skipped. Stops at the end of the period, or now.
const PLAY = { on: false, at: 0, rooms: [], speed: 10, timer: 0, last: 0, busy: {} };
try { PLAY.speed = +localStorage.getItem("vigie_play_speed") || 10; } catch (_) {}
const preImg = new Map();  // signed url -> Image (preloaded)
function preload(path) {
  const url = signedNow(path, false);
  if (!url) return false;
  let im = preImg.get(url);
  if (!im) { im = new Image(); im.src = url; preImg.set(url, im); if (preImg.size > 400) preImg.delete(preImg.keys().next().value); }
  return im.complete && im.naturalWidth > 0;
}
function playButtons() {
  const b = $("tl-play"), icon = PLAY.on ? "pause" : "play";
  if (b.dataset.ic !== icon) { b.dataset.ic = icon; b.innerHTML = ic(icon); }
  b.classList.toggle("on", PLAY.on);
  $("tl-speed").classList.toggle("playing", PLAY.on);
  b.disabled = !PLAY.on && !SYNC && !(lastRoom && capRooms().includes(lastRoom));
}
function playStop() {
  if (!PLAY.on) return;
  PLAY.on = false; clearInterval(PLAY.timer);
  playButtons();
}
function playStart() {
  zoomPlayPrep();  // the viewer open on a camera the capture takes: the film plays there
  const rooms = SYNC ? capRooms() : [lastRoom].filter((r) => r && capRooms().includes(r));
  if (!rooms.length) return;
  const [t0, t1] = tlRange();
  let at = (lastRoom && cursorOf(lastRoom)) || t0;
  if (at < t0 || at >= Math.min(t1, nowS()) - 10) at = t0;  // live or outside the period: from its start
  Object.assign(PLAY, { on: true, at, rooms, last: performance.now() });
  rooms.forEach((r) => capShow(r, at));
  renderCams();
  PLAY.timer = setInterval(playTick, 250);
  playButtons();
}
function playWin(room) {  // the window holding the playhead: the card's, else the prefetched one (then the card's)
  const W = capWin(room, PLAY.at);
  if (W) return W;
  const P = capWin("p:" + room, PLAY.at);
  if (P) { capImgs[room] = P; delete capImgs["p:" + room]; return P; }
  return null;
}
function playFetch(room, at, key) {
  const k = key + "@" + room;
  if (PLAY.busy[k]) return;
  PLAY.busy[k] = true;
  loadCapImages(room, at, key === "c" ? room : "p:" + room).finally(() => { delete PLAY.busy[k]; });
}
function playTick() {
  const nowMs = performance.now(), dt = (nowMs - PLAY.last) / 1000;
  PLAY.last = nowMs;
  const end = Math.min(tlRange()[1], nowS());
  PLAY.rooms = PLAY.rooms.filter((r) => view[r]?.cap);  // a card sent live or to an event leaves the film
  if (!PLAY.rooms.length) return playStop();
  PLAY.at += dt * PLAY.speed;
  // in a stretch without any image on any of its cameras: on to the next stretch
  const spans = PLAY.rooms.flatMap((r) => (S.cameras.find((c) => c.room === r)?.captures || []).map((k) => [k.t0, k.t1 ?? nowS()]));
  if (spans.length && !spans.some(([a, b]) => PLAY.at >= a && PLAY.at <= b)) {
    const next = spans.map(([a]) => a).filter((a) => a > PLAY.at).sort((x, y) => x - y)[0];
    if (next != null) PLAY.at = next;
  }
  if (PLAY.at >= end) { PLAY.at = end; playStop(); }
  let changed = false;
  for (const r of PLAY.rooms) {
    const v = view[r], W = playWin(r);
    if (!W) { playFetch(r, PLAY.at, "c"); continue; }
    if (W.until - PLAY.at < Math.max(300, PLAY.speed * 3)) playFetch(r, W.until + 900, "p");  // the next window, ahead of time
    const L = W.L;
    if (!L.length) continue;
    const want = Math.max(0, L.findLastIndex((x) => x.t <= PLAY.at));
    for (let j = want + 1; j <= want + 8 && j < L.length; j++) preload(L[j].path);
    const cur = L.findIndex((x) => x.t === v.cap.at);
    let pick = -1;
    for (let j = want; j > cur && j >= 0; j--) if (preload(L[j].path)) { pick = j; break; }  // the latest one ready
    if (pick >= 0) { v.cap.at = L[pick].t; v.cap.i = pick; changed = true; }
  }
  if (changed || !PLAY.on) renderCams();
}
$("tl-play").onclick = () => (PLAY.on ? playStop() : playStart());

// ---- What ◀ ▶ (the cards) and ← → (the viewer) step through, for a camera the capture takes (the header's arrows
// button, remembered): events (an event's own pictures first in the viewer; from a capture image, the event before
// or after it), or every capture image (from an event or live, the one just before or after that moment).
let STEP_ALL = false;
try { STEP_ALL = localStorage.getItem("vigie_step") === "all"; } catch (_) {}
function stepButton() {
  const b = $("tl-step"), t = STEP_ALL ? "Arrows: all images" : "Arrows: events";
  b.innerHTML = ic(STEP_ALL ? "filmstrip" : "image-multiple-outline");
  b.classList.toggle("on", STEP_ALL);
  b.setAttribute("aria-label", t); b.dataset.tipid = "tl-step"; b.dataset.tip = esc(t);
}
$("tl-step").onclick = () => {
  STEP_ALL = !STEP_ALL;
  try { localStorage.setItem("vigie_step", STEP_ALL ? "all" : "events"); } catch (_) {}
  stepButton(); showTip($("tl-step"));
  renderCams();
  if ($("zoom").open) showZoom();
};
stepButton();
$("tl-sync").onclick = () => setSync(!SYNC);
// The speed, next to ▶ in its pill: a click goes to the next one (5× → … → 240× → 5×), remembered.
const SPEEDS = [5, 10, 30, 60, 120, 240];
if (!SPEEDS.includes(PLAY.speed)) PLAY.speed = 10;
function speedButton() {
  const b = $("tl-speed"), i = SPEEDS.indexOf(PLAY.speed), next = SPEEDS[(i + 1) % SPEEDS.length];
  b.textContent = `${PLAY.speed}×`;
  b.dataset.tip = `Speed ${PLAY.speed}× · click: ${next}×`; b.setAttribute("aria-label", b.dataset.tip);
}
$("tl-speed").onclick = () => {
  PLAY.speed = SPEEDS[(SPEEDS.indexOf(PLAY.speed) + 1) % SPEEDS.length];
  try { localStorage.setItem("vigie_play_speed", String(PLAY.speed)); } catch (_) {}
  speedButton(); showTip($("tl-speed"));
};
speedButton();
$("tl-sync").classList.toggle("on", SYNC);
const phoneMQ = matchMedia("(max-width: 700px)");
function placePlayback() {  // sync and speed move (their handlers stay): header on wide screens, period card on phones
  if (zoomBarRoom()) return;  // the period bar is in the viewer: they're placed back when it closes
  $("hd-only").before($("tl-step"));  // the arrows button: always in the header, with HD
  if (phoneMQ.matches) $("p-pb").append($("tl-sync"), $("tl-speed"));
  else { $("tl-period").after($("tl-sync")); $("tl-play").after($("tl-speed")); }  // pin | sync, play | speed, arrows | HD
}
phoneMQ.addEventListener("change", placePlayback);
placePlayback();

