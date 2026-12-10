// ---- Media viewer: a camera event (its pictures and its clip, with its details below), a live camera (its picture
// keeps refreshing), a journal picture or an LLM call's image (the pictures next to it). ← → or the thumbnails browse.
// From a camera (an event or live), the period bar (#pbar) comes along, in its own box above the picture, the header's
// play, speed and HD in its title; it is the zone's timeline there: its drags set the period, a marker opens that
// event, a click elsewhere the capture's image at that moment. ← → past an event's first or last picture go on to the
// older or newer event (swipes too, on a phone). An event or a capture image outside the period moves the period to
// it (same length). ▶ plays this camera, here.
// The header's arrows button (#tl-step, playback.js) comes along too: ← → from event to event, or through every capture image.
const Z0 = () => ({ items: [], idx: 0, room: null, live: false, cap: [], pills: "", tail: "", evT: 0, capt: null, follow: false, tok: 0 });
let Z = Z0();
const zAnchor = Object.fromEntries(["pbar", "hd-only"].map((id) => { const a = document.createComment(id); $(id).before(a); return [id, a]; }));
function zoomBarRoom() { return $("zoom").open && $("pbar").closest("#zoom") ? Z.room : null; }  // the camera whose viewer holds the period bar (hoisted: playback.js asks at load)
const stepAll = () => STEP_ALL && !!Z.room && capRooms().includes(Z.room);  // ← → through every capture image
function adjEventAt(room, t, d) {  // the nearest event with pictures before (d < 0) or after (d > 0) the moment t
  const hist = camHist(room).filter(hasMedia);  // newest first
  return d < 0 ? hist.find((h) => h.t < t) : hist.findLast((h) => h.t > t);
}
function zoomTakeBar(on) {
  if (on === !!$("pbar").closest("#zoom")) return;
  $("zoom").classList.toggle("cam", on);  // two boxes: the bar, the picture
  pWide = false;  // the viewer's bar starts on the period alone; the page's gets its margin back
  if (on) { $("zoom-top").append($("pbar")); $("p-pb").append($("tl-play"), $("tl-speed"), $("tl-step"), $("hd-only")); }
  else {
    zAnchor.pbar.after($("pbar")); zAnchor["hd-only"].after($("hd-only"));
    $("tl-pbh").append($("tl-play")); $("tl-step").hidden = false;
    placePlayback();  // the arrows button, sync and speed back where the screen wants them
  }
  fitBar(false); drawBar();  // at once: the period alone in the viewer, with its margin on the page
}
function zoomHold(t) {  // the period moves to an event or a capture image outside it, keeping its length
  const [a, b] = tlRange(), sp = b - a;
  if (!t || (t >= a && t <= b)) return;
  const e = Math.min(nowS(), t + sp / 2);
  setPeriod(e - sp, e);
}
function zoomPlayPrep() {  // ▶ with the viewer on a camera the capture takes: its card on the viewer's moment, the viewer follows the film
  if (!$("zoom").open || !Z.room || !capRooms().includes(Z.room)) return;
  const room = Z.room, at = Z.capt?.at || Z.evT;
  lastRoom = room;
  if (at) capShow(room, at); else toLive(room);  // live: from the period's start
  if (Z.live) { Z.live = false; hdRoom = null; }  // its HD frames stop: the film's images now
  Z.follow = true;
}
function openViewer(items, idx = 0, { room = null, live = false, cap = [], pills = "", tail = "", note = "", evT = 0, capt = null } = {}) {
  // cap: the title's first pills; pills: html after them (the status); tail: html after the picture's own pill (the LLM button); note: the text over the picture
  if (Z.follow && PLAY.on) playStop();  // another picture asked for: the film stops
  Z = { ...Z, items, idx: Math.max(0, Math.min(idx, items.length - 1)), room, live, cap, pills, tail, evT, capt, follow: false };
  $("zoom-note").innerHTML = note; $("zoom-note").classList.remove("open");
  if (room && capRooms().includes(room)) { lastRoom = room; playButtons(); }  // ▶ plays this camera
  if (room && !live) zoomHold(evT || capt?.at);
  zoomTl();
  if (!$("zoom").contains(tip)) $("zoom").append(tip);  // the dialog is in the top layer: the tooltip must be inside it
  $("zoom-thumbs").innerHTML = items.length < 2 ? "" : items.map((it, i) => it.kind === "video"
    ? `<span class="zth zv" data-zi="${i}"><video src="${esc(it.src)}" muted preload="metadata"></video><b>${ic("play")}</b></span>`
    : `<img class="zth" data-zi="${i}" src="${esc(it.src)}" alt="" onerror="this.outerHTML='<span class=&quot;zth gone&quot; data-zi=&quot;${i}&quot;></span>'">`).join("");  // gone: a grey tile
  showZoom();
  if (!$("zoom").open) $("zoom").showModal();
  zoomTakeBar(!!room && !!cardOf(room));
  if (zoomBarRoom()) $("tl-step").hidden = !capRooms().includes(room);  // only a camera the capture takes has images between its events
}
function openZoom(img) {  // a journal picture or an LLM call's image, with its neighbours
  const box = img.closest(".tl-imgs, .imgs");
  const imgs = box ? [...box.querySelectorAll("img")].filter((x) => x.style.display !== "none") : [img];
  openViewer(imgs.map((x) => ({ src: x.currentSrc || x.src, kind: "img", cap: x.dataset.cap || x.title || "" })), imgs.indexOf(img));
}
const camHist = (room) => [...(S?.cameras.find((c) => c.room === room)?.history || [])].reverse();  // newest first
const hasMedia = (ev) => evFiles(ev).files.length > 0 || !!ev.video;
async function openEvent(room, ev, at = "def") {  // at: "def" (its usual first picture), "first", "last" (its last image)
  const tok = ++Z.tok;
  const { files, def } = evFiles(ev);
  const urls = await Promise.all(files.map(mediaUrl));
  const vurl = ev.video ? await mediaUrl(ev.video) : null;
  if (tok !== Z.tok) return;  // another event was asked for meanwhile (an arrow held down)
  const name = (i) => i === files.length - 1 && ev.hd ? "HD" : (ev.mode === "check" || ev.mode === "garden") && files.length > 1
    ? (i === files.length - 1 ? "latest" : "previous") : "";
  const items = files.map((f, i) => ({ src: urls[i], kind: "img", cap: name(i) })).filter((x) => x.src);
  if (vurl) items.push({ src: vurl, kind: "video", cap: "" });
  if (!items.length) return;
  const imgs = items.filter((x) => x.kind === "img");
  const first = at === "first" ? 0 : at === "last" ? items.indexOf(imgs[imgs.length - 1] || items[items.length - 1])
    : items.findIndex((x) => x.src === urls[def]);
  openViewer(items, first < 0 ? 0 : first, { room, cap: [roomName(room), when(ev.t)], pills: camStatusPill(ev), tail: evCallsBtn(ev), note: evNote(ev), evT: ev.t });
}
async function openCapture(room, n) {  // the viewer on one capture image: n = {at, i} in the viewer's window
  const tok = ++Z.tok;
  const W = capWin("z:" + room, n.at), x = W && W.L[n.i];
  if (!x) return;
  const src = await mediaUrl(x.path);
  if (tok !== Z.tok || !src) return;
  for (const j of [n.i - 2, n.i - 1, n.i + 1, n.i + 2]) if (W.L[j]) signedNow(W.L[j].path, false);
  openViewer([{ src, kind: "img", cap: x.hd ? "HD" : "" }], 0,
    { room, cap: [roomName(room), "capture", when(x.t)], capt: { at: x.t, i: n.i } });
}
function adjEvent(room, t, d) {  // the nearest event with pictures, older (d < 0) or newer (d > 0) than t; live (t = 0) is the newest
  const hist = camHist(room);
  let i = t ? hist.findIndex((h) => h.t === t) : -1;
  if (t && i < 0) return null;
  for (i -= d; i >= 0 && i < hist.length; i -= d) if (hasMedia(hist[i])) return hist[i];
  return null;
}
const zoomTl = () => drawBar();  // the viewer's timeline is the period bar: its selected marker, its line at the image shown
function zoomPickEvent(t) {  // a marker on the viewer's bar: that event, here (the card underneath keeps what it shows)
  if (Z.follow && PLAY.on) playStop();
  const e = camHist(Z.room).find((h) => h.t === t);
  tip.hidden = true; tipEl = null;
  if (e && e.mode === "area") zoomPickMoment(e.t);  // no picture of its own: the capture's image at that moment
  else if (e && e.t !== Z.evT) openEvent(Z.room, e);
}
function zoomPickMoment(at) {  // the viewer's bar elsewhere: the capture's image nearest that moment
  if (Z.follow && PLAY.on) playStop();
  const room = Z.room;
  tip.hidden = true; tipEl = null;
  if (!room || !capRooms().includes(room)) return;
  at = Math.min(at, nowS());
  loadCapImages(room, at, "z:" + room).then((W) => { if (W.L.length && room === Z.room) openCapture(room, { at, i: capNearest(W.L, at) }); });
}
function showZoom() {
  const it = Z.items[Z.idx]; if (!it) return;
  const img = $("zoom-img"), vid = $("zoom-vid"), isVid = it.kind === "video";
  $("zoom-pz").hidden = isVid; vid.hidden = !isVid; $("zoom-ctl").hidden = !isVid; zoomGone(it.src === goneSrc);  // the same src again: no new error event
  if (isVid) { if (vid.getAttribute("src") !== it.src) { vid.src = it.src; vid.play().catch(() => {}); } }
  else { vid.pause(); img.src = it.src; pzFollow(it); }  // the picture's zoom (pinchzoom.js): kept on the same camera
  $("zoom-open").href = it.src;
  const tag = Z.live ? document.querySelector(`.cam[data-room="${Z.room}"] .view .tag`)?.textContent.trim() : "";
  const pill = (t) => `<span class="zp">${esc(t)}</span>`;
  const pos = [it.cap, Z.items.length > 1 ? `${Z.idx + 1}/${Z.items.length}` : ""].filter(Boolean).join(" · ");
  $("zoom-cap").innerHTML = (Z.live ? [roomName(Z.room), tag] : Z.cap).filter(Boolean).map(pill).join("") + Z.pills + (pos ? pill(pos) : "") + Z.tail;
  const ev = Z.room && !Z.live;  // a camera event: the arrows go on to the next events
  if (Z.capt || (stepAll() && !Z.live)) { $("zoom-prev").hidden = $("zoom-next").hidden = false; return; }  // a capture image, or every image: older / newer ones
  if (stepAll()) { $("zoom-prev").hidden = false; $("zoom-next").hidden = true; return; }  // live, every image: the capture's latest
  $("zoom-prev").hidden = !(Z.items.length > 1 || (Z.room && (Z.idx > 0 || adjEvent(Z.room, Z.evT, -1))));
  $("zoom-next").hidden = !(ev ? Z.idx < Z.items.length - 1 || adjEvent(Z.room, Z.evT, 1) : Z.items.length > 1);
  document.querySelectorAll("#zoom-thumbs .zth").forEach((x) => x.classList.toggle("on", +x.dataset.zi === Z.idx));
}
// The image or clip shown is missing (a 404: deleted, or never saved): a grey block in its place, as on the card.
let goneSrc = "";
function zoomGone(on) {
  const it = Z.items[Z.idx], g = $("zoom-gone");
  goneSrc = on ? it?.src || "" : "";
  g.hidden = !on; $("zoom-pz").classList.toggle("gone", on); $("zoom-vid").classList.toggle("gone", on);
  if (on) { g.textContent = `${it?.kind === "video" ? "clip" : "image"} not available (deleted or not saved)`; $("zoom-ctl").hidden = true; }
}
for (const el of [$("zoom-img"), $("zoom-vid")])  // only the item still shown (not one stepped away from, nor a cleared src)
  el.addEventListener("error", () => { const src = el.getAttribute("src"); if (src && src === Z.items[Z.idx]?.src) zoomGone(true); });
function stepZoom(d) {
  if (Z.follow && PLAY.on) playStop();  // ← → during the film: it stops on the image shown, then steps
  const all = stepAll();
  if (Z.room && Z.capt && !all) {  // a capture image, events only: the event before / after it
    const nb = adjEventAt(Z.room, Z.capt.at, d);
    if (nb) openEvent(Z.room, nb, d < 0 ? "last" : "first");
    else if (d < 0 && camHist(Z.room).length <= 25) load();  // the oldest one loaded: fetch the older events
    return;
  }
  if (all && !Z.capt) {  // an event or live, every image: the capture image just before / after that moment
    if (Z.live && d > 0) return;
    const room = Z.room, at = Z.live ? nowS() : Z.evT, tok = Z.tok;
    loadCapImages(room, at, "z:" + room).then((W) => {
      if (tok !== Z.tok || !W.L.length) return;
      const i = d < 0 ? W.L.findLastIndex((x) => x.t < at) : W.L.findIndex((x) => x.t > at);
      if (i >= 0) openCapture(room, { at: W.L[i].t, i });
    });
    return;
  }
  if (Z.room && Z.capt) {  // a capture image, every image: the older / newer one
    const room = Z.room, tok = Z.tok;
    capStep("z:" + room, room, Z.capt, d).then((n) => { if (n && tok === Z.tok) openCapture(room, n); });
    return;
  }
  if (Z.room) {  // a camera: within the event, then on to the older / newer event; no wrapping
    const j = Z.idx + d;
    if (!Z.live && j >= 0 && j < Z.items.length) { Z.idx = j; showZoom(); return; }
    const nb = adjEvent(Z.room, Z.live ? 0 : Z.evT, d);
    if (nb) openEvent(Z.room, nb, d < 0 ? "last" : "first");
    else if (d < 0 && camHist(Z.room).length <= 25) load();  // the oldest one loaded: fetch the older events (as the card's ◀)
    return;
  }
  if (Z.items.length > 1) { Z.idx = (Z.idx + d + Z.items.length) % Z.items.length; showZoom(); }
}
function followZoom() {  // the cards were redrawn: the viewer's timeline too; a live camera's viewer follows its new picture
  if (!$("zoom").open) return;
  const v = Z.follow && PLAY.on && PLAY.rooms.includes(Z.room) && view[Z.room];
  const cimg = v?.cap && document.querySelector(`.cam[data-room="${Z.room}"] .view img`);
  if (cimg) {  // the film: the card's capture image, here; its window becomes the viewer's (← → once it stops)
    const W = capImgs[Z.room];
    if (W) capImgs["z:" + Z.room] = W;
    Object.assign(Z, { capt: { at: v.cap.at, i: W ? capNearest(W.L, v.cap.at) : 0 }, evT: 0, idx: 0, pills: "", tail: "",
      items: [{ src: cimg.getAttribute("src"), kind: "img", cap: "" }], cap: [roomName(Z.room), "capture", when(v.cap.at)] });
    $("zoom-note").innerHTML = ""; $("zoom-thumbs").innerHTML = "";
    zoomTl(); showZoom(); return;
  }
  zoomTl();
  if (!Z.live) { if (Z.room) showZoom(); return; }  // the arrows: an older event may have been loaded
  if (isPrivate(camOf(Z.room))) { $("zoom").close(); return; }  // privacy mode: no live image, not even the last one
  const img = document.querySelector(`.cam[data-room="${Z.room}"] .view img`);
  if (img) { Z.items = [{ src: img.getAttribute("src"), kind: "img" }]; Z.idx = 0; showZoom(); }
}
const noteFits = (n) => !n.classList.contains("open") && n.scrollWidth <= n.clientWidth;  // closed and not cut: nothing more to show
$("zoom-note").onpointerenter = () => { const n = $("zoom-note"); n.classList.toggle("fits", noteFits(n)); };  // the pointer cursor only where a click opens it
$("zoom-note").onclick = (ev) => {
  ev.stopPropagation();
  const n = $("zoom-note");
  if (noteFits(n)) return;  // opening a one-line text would only move it
  n.classList.toggle("open");
};
// A clip: our own controls in the bottom stack (right of the thumbnails, never under them): play, time, seek, sound, full
// screen (the clip alone, with the browser's controls while there: ours stay behind; an iPhone: its own player).
// A click on the clip or Space plays / pauses it.
{
  const vid = $("zoom-vid"), seek = $("zc-seek");
  const mmss = (s) => { s = Math.max(0, Math.floor(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
  const paint = () => {
    $("zc-play").innerHTML = ic(vid.paused ? "play" : "pause");
    $("zc-mute").innerHTML = ic(vid.muted ? "volume-off" : "volume-high");
    $("zc-time").textContent = `${mmss(vid.currentTime)} / ${mmss(vid.duration)}`;
    if (document.activeElement !== seek) seek.value = vid.duration ? Math.round(vid.currentTime / vid.duration * 1000) : 0;
  };
  for (const e of ["play", "pause", "timeupdate", "loadedmetadata", "durationchange", "volumechange", "ended", "emptied"]) vid.addEventListener(e, paint);
  const toggle = () => { if (vid.paused) vid.play().catch(() => {}); else vid.pause(); };
  $("zc-play").onclick = toggle;
  vid.addEventListener("click", () => { if (!vid.controls) toggle(); });  // full screen: the browser's controls do it
  seek.oninput = () => { if (vid.duration) vid.currentTime = seek.value / 1000 * vid.duration; };
  seek.onchange = () => seek.blur();
  $("zc-mute").onclick = () => { vid.muted = !vid.muted; };
  const fs = vid.requestFullscreen ? () => vid.requestFullscreen().catch(() => { fsOn = false; }) : vid.webkitEnterFullscreen ? () => vid.webkitEnterFullscreen() : null;
  $("zc-full").hidden = !fs;
  let fsOn = false, fsLeft = 0;  // ours: the Escape that leaves full screen may reach the viewer before the browser says it left
  $("zc-full").onclick = () => { if (fs) { fsOn = true; fs(); } };
  document.addEventListener("fullscreenchange", () => {
    vid.controls = document.fullscreenElement === vid;
    if (!document.fullscreenElement) { fsOn = false; fsLeft = Date.now(); }
  });
  vid.addEventListener("webkitendfullscreen", () => { fsOn = false; fsLeft = Date.now(); });  // an iPhone's own player
  $("zoom").addEventListener("cancel", (ev) => { if (fsOn || document.fullscreenElement || Date.now() - fsLeft < 800) ev.preventDefault(); });  // Escape: out of full screen only
  $("zoom").addEventListener("close", () => { if (document.fullscreenElement) document.exitFullscreen().catch(() => {}); });
  document.addEventListener("keydown", (ev) => {
    if (ev.key !== " " || !$("zoom").open || vid.hidden || ev.target.closest?.("button, input, select, textarea")) return;
    ev.preventDefault(); toggle();
  });
}
$("zoom-close").onclick = () => $("zoom").close();
$("zoom-prev").onclick = () => stepZoom(-1);
$("zoom-next").onclick = () => stepZoom(1);
$("zoom-thumbs").addEventListener("click", (ev) => { const th = ev.target.closest(".zth"); if (th) { Z.idx = +th.dataset.zi; showZoom(); } });
$("zoom").addEventListener("click", (ev) => { if (ev.target === $("zoom")) $("zoom").close(); });  // backdrop
$("zoom").addEventListener("close", () => {
  const vid = $("zoom-vid"); vid.pause(); vid.removeAttribute("src"); vid.load();
  zoomTakeBar(false);  // the period bar and the controls back in the page
  $("zoom-img").removeAttribute("src"); $("zoom-thumbs").innerHTML = "";
  pzReset(null);  // the next opening starts on the whole picture
  Z = { ...Z0(), tok: Z.tok + 1 };  // an event still being signed won't reopen the viewer
  hdRoom = null;  // its HD frames stop; the card goes back to its own polling
  document.body.append(tip); tip.hidden = true; tipEl = null;
});
// Swipes (a phone): on a card's picture they press its ◀ ▶; in the viewer they step like ← → (not while the picture
// is zoomed: a drag pans it, pinchzoom.js). Left = newer / next.
let swipe = null, swallowClick = 0;
document.addEventListener("touchstart", (ev) => {
  const z = ev.target.closest?.("#zoom .zmedia"), v = !z && ev.target.closest?.(".cam .view");
  if (ev.touches.length !== 1 || (!z && !v) || pzZoomedAt(ev.target) || ev.target.closest("button, a, .zthumbs, .zctl")) { swipe = null; return; }
  const p = ev.touches[0];
  swipe = { x: p.clientX, y: p.clientY, zoom: !!z, room: v && v.closest(".cam").dataset.room };
}, { passive: true });
document.addEventListener("touchmove", (ev) => { if (swipe && ev.touches.length > 1) swipe = null; }, { passive: true });
document.addEventListener("touchend", (ev) => {
  const s = swipe; swipe = null;
  if (!s) return;
  const p = ev.changedTouches[0], dx = p.clientX - s.x, dy = p.clientY - s.y;
  if (Math.abs(dx) < 40 || Math.abs(dx) < 1.5 * Math.abs(dy)) return;
  swallowClick = Date.now();
  const d = dx < 0 ? 1 : -1;  // finger to the left: the next (newer) one
  if (s.zoom) { if ($("zoom").open) stepZoom(d); return; }
  // the card may have been redrawn during the swipe: its buttons, found again
  const b = document.querySelector(`.cam[data-room="${s.room}"] .view .step.${d > 0 ? "next" : "prev"}`);
  if (b && !b.disabled) b.click();
}, { passive: true });
document.addEventListener("click", (ev) => {  // a swipe isn't a tap: no viewer opening on its way
  if (Date.now() - swallowClick < 400 && ev.target.closest?.(".cam .view img, #zoom .zmedia")) { ev.stopPropagation(); ev.preventDefault(); }
}, true);
document.addEventListener("keydown", (ev) => {
  // on the video the arrows seek; on the period bar's handles they move them (default prevented); a picker keeps its own
  if (!$("zoom").open || ev.defaultPrevented || ev.target.tagName === "VIDEO" || ev.target.closest?.("select, input")) return;
  if (ev.key === "ArrowLeft") stepZoom(-1); else if (ev.key === "ArrowRight") stepZoom(1);
});

