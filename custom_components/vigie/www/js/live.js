// ---- Live pictures: they come from Vigie, never straight from the camera, and never for a camera in privacy mode
// (its live view is a grey box with an eye-off icon; its past is still shown). Pushed (vigie/live/subscribe): every
// new image Vigie keeps, whoever asked for it (the capture, the alarm's checks), is shown at once. A camera the capture
// takes (vigie/state's `images.captured`: the capture runs, the camera is in capture.rooms, not private) is never asked
// for: when its pushes stop, Vigie itself is leaving it alone (a backoff after failures, an urgent action, an HD frame
// still running) and vigie/image would refuse too; after LIVE_STALE without a push (HD_STALE without an HD frame, with
// the HD button on) its last picture is dimmed, "not answering". Any other camera (the capture off, or not in capture.rooms) is pulled: asked for (vigie/image) at each
// poll (3 s), one request at a time: Vigie's latest image if recent enough, else a new one through its queue (the
// alarm's requests go first). With the HD button on, a camera with HD frames shows only those, on its card and in the
// viewer: a captured one the capture's (pushed every capture.hd_every); a pulled one asks for one every HD_POLL, and
// while it is opened in the viewer hdLive asks for them one after the other. A camera without HD frames keeps
// all its images. The next picture is preloaded and swapped in when it is there, so nothing blinks.
const liveImg = {};  // room -> {src, at, kind, key: shown; loading: the key being preloaded; busy, tick, none, hdAsked;
                     //          pushAt, hdPushAt: the last push, HD push received (ms, the browser's clock); hd: the last HD frame pushed}
// Backend values mirrored here (capture.every and capture.hd_every can be changed in Settings: these don't follow)
const LIVE_STALE = 12000;  // ms without a push: a captured camera is "not answering" (capture.every, 3.3 s, + timeouts.hd, 8 s)
const HD_STALE = 20000;  // the same for its HD frames, with the HD button on (capture.hd_every, 10 s, + timeouts.hd, 8 s, + margin)
const HD_POLL = 10000;  // ms between two HD frames a card asks for (a pulled camera): capture.hd_every, the capture's pace
const HD_FRESH = 15000;  // ms: the last HD frame pushed is shown at once if this recent (capture.hd_every + margin)
const camOf = (room) => S?.cameras?.find((c) => c.room === room);
const isPrivate = (c) => !!c?.privacy && c.privacy.state !== "off";  // as the capture sees it: unavailable is private too
const pulled = (room) => { const c = camOf(room); return !!c && !c.images?.captured && !isPrivate(c); };
const hdOnlyCam = (room) => HD_ONLY && !!camOf(room)?.hd;
let liveSince = Date.now();  // the subscription (re)made: a captured camera's silence counts from then at most
function liveStale(room) {  // a captured camera's pushes stopped (with the HD button on: its HD frames)
  const L = liveImg[room] || {}, now = Date.now();
  return now - Math.max(L.pushAt || 0, liveSince) > LIVE_STALE
    || (hdOnlyCam(room) && now - Math.max(L.hdPushAt || 0, liveSince) > HD_STALE);
}
function onLive(r) {  // a pushed image
  const L = liveImg[r.room] || (liveImg[r.room] = {});
  if (camOf(r.room)?.images?.captured && liveStale(r.room)) scheduleCams();  // it was dimmed: drawn again
  L.pushAt = Date.now();  // every push counts, the SD ones skipped below too
  if (r.kind === "hd") { L.hd = r; L.hdPushAt = L.pushAt; }
  if (L.at && r.t * 1000 < L.at) return;  // older than the picture shown
  if (hdOnlyCam(r.room) && r.kind !== "hd") return;
  showLive(r.room, r);
}
function hdOnlySwitched() {  // the HD button toggled: each card shows its last HD frame at once (if recent), polls again
  for (const [room, L] of Object.entries(liveImg)) {
    L.tick = null; L.hdAsked = 0;
    if (hdOnlyCam(room) && L.hd && L.kind !== "hd" && Date.now() - L.hd.t * 1000 < HD_FRESH) showLive(room, L.hd);
  }
}
let liveUnsub = null;  // the subscription's unsubscribe, "pending" while it is being made
async function liveSubscribe(on) {  // only while the page is visible: a hidden tab gets nothing
  if (on && !liveUnsub) {
    liveUnsub = "pending"; liveSince = Date.now();
    try {
      const u = await (await hassConn()).subscribeMessage(onLive, { type: "vigie/live/subscribe" });
      if (liveUnsub === "pending") { liveUnsub = u; liveSince = Date.now(); }
      else Promise.resolve().then(u).catch(() => {});  // hidden meanwhile
    } catch (_) { if (liveUnsub === "pending") liveUnsub = null; }  // refused: the captured cameras end up "not answering"
  } else if (!on && liveUnsub) {
    const u = liveUnsub; liveUnsub = null;
    if (typeof u === "function") Promise.resolve().then(u).catch(() => {});
  }
}
function liveViewerOpened(room) {  // a live camera opened in the viewer: with the HD button on, its HD frames
  if (!HD_ONLY) return;
  const hd = liveImg[room]?.hd;
  if (hd && Date.now() - hd.t * 1000 < HD_FRESH) showLive(room, hd);  // the last one at once
  if (pulled(room)) hdLive(room);  // a captured camera's are pushed
}
let hdRoom = null;  // the pulled camera whose HD frames the viewer is getting: its card shows them, no SD polling
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
function showLive(room, r) {  // a vigie/image answer -> preloaded, then shown (true: a new picture was shown)
  const L = liveImg[room] || (liveImg[room] = {});
  if (!r) { if (!L.src) { L.none = true; scheduleCams(); } return Promise.resolve(false); }
  const key = `${r.kind}:${r.t}`;
  if (key === L.key || key === L.loading) return Promise.resolve(false);
  L.loading = key;
  return new Promise((ok) => {
    const im = new Image();
    im.onload = () => {
      if (L.loading === key) {
        const first = !L.src;
        Object.assign(L, { src: r.url, at: r.t * 1000, kind: r.kind, key, loading: null, none: false });
        if (first || !paintLive(room)) scheduleCams();  // the card's markup changes only for its first picture
      }
      ok(true);
    };
    im.onerror = () => { if (L.loading === key) L.loading = null; ok(false); };
    im.src = r.url;
  });
}
// A live card's picture is not in its markup (a new one every 3 s would replace the whole card and redraw every
// timeline): paintLive swaps its <img> src (already preloaded) and its age in place.
const LIVE_IMG = "\u0000live";
function paintLive(room, follow = true) {  // false: no live <img> on that card (drawn otherwise): a full redraw is needed
  const L = liveImg[room], card = document.querySelector(`.cam[data-room="${room}"]`);
  const img = card?.querySelector(".view img.liveimg");
  if (!img || !L?.src) return false;
  const old = img.getAttribute("src");
  if (old !== L.src) {
    img.closest(".view").style.backgroundImage = `url('${old || L.src}')`;  // under it while the new one decodes
    img.src = L.src;
    const tag = card.querySelector(".liveago");
    if (tag) { tag.innerHTML = agoStable(L.at / 1000); tickAgo(); }
    if (follow && Z.live && Z.room === room) followZoom();
  }
  return true;
}
function liveSrc(room, tick) {  // the card's live picture: pushed; a pulled camera is also asked at each poll
  const L = liveImg[room] || (liveImg[room] = {});
  const hd = hdOnlyCam(room);
  if (pulled(room) && hdRoom !== room && !L.busy && L.tick !== tick && !(hd && Date.now() - (L.hdAsked || 0) < HD_POLL)) {
    L.busy = true; L.tick = tick;
    if (hd) L.hdAsked = Date.now();
    ws({ type: "vigie/image", room, want: hd ? "hd" : "sd" })
      .then((r) => showLive(room, r && hd && r.kind !== "hd" && L.src ? null : r))  // HD only: an SD fallback only when nothing is shown yet
      .catch(() => {}).finally(() => { L.busy = false; });
  }
  return L;
}
let hdRun = 0;  // the running hdLive loop: a new one (HD button off then on) ends the previous one
async function hdLive(room) {  // a pulled camera opened in the viewer: HD frames one after the other, 5 min at most
  const until = Date.now() + 300000, run = ++hdRun;
  const mine = () => run === hdRun && hdRoom === room;
  hdRoom = room;
  try {
    while (mine() && pulled(room) && $("zoom").open && Z.live && Z.room === room && Date.now() < until) {
      if (document.hidden) { await sleep(1000); continue; }
      const r = await ws({ type: "vigie/image", room, want: "hd" }).catch(() => null);
      if (!mine()) return;
      if (!(await showLive(room, r))) await sleep(1000);  // nothing new (camera busy): a bit later
    }
  } finally { if (mine()) hdRoom = null; }
}

