// ---- One click handler for everything drawn again at each poll (cards, timelines, journal, tests buttons).
document.addEventListener("click", (ev) => {
  const t = ev.target;
  const camdev = t.closest("[data-camdev]");
  if (camdev) { openCameraDevice(camdev.dataset.camdev); return; }
  if (t.matches(".cam .view img")) {
    const room = t.closest(".cam").dataset.room, v = view[room];
    const ev = v.t ? S.cameras.find((c) => c.room === room)?.history.find((h) => h.t === v.t) : null;
    if (ev) openEvent(room, ev);
    else if (v.cap) {  // the capture image shown: the viewer on it, with the camera's timeline and ← →
      const at = v.cap.at;
      loadCapImages(room, at, "z:" + room).then((W) => { if (W.L.length) openCapture(room, { at, i: capNearest(W.L, at) }); });
    }
    else { openViewer([{ src: t.getAttribute("src"), kind: "img" }], 0, { room, live: true }); liveViewerOpened(room); }
    return;
  }
  if (t.matches(".tl-imgs img, .calls .imgs img")) { openZoom(t); return; }
  const sh = t.closest(".sess");
  if (sh && sh.dataset.more) {  // expand / collapse; collapsing unselects a session that would be hidden
    const expanded = $("journal").querySelectorAll('.sess[data-sess]:not([data-sess="system"])').length > JOURNAL_SHOWN;
    allSessions = !expanded;
    const idx = [...(S.sessions || [])].reverse().findIndex((x) => x.id === selectedSession);
    if (expanded && journalTab === "sessions" && idx >= JOURNAL_SHOWN) closeJournal();
    renderJournal(); return;
  }
  if (sh) { openJournal(sh.dataset.sess, true); return; }
  const mk = t.closest(".cam .mk[data-mk]");
  if (mk) {  // a motion key point: the capture's image at its start
    const room = mk.dataset.mk;
    if (S.cameras.find((c) => c.room === room)?.capture) capGoto(room, +mk.dataset.t);
    return;
  }
  const tlc = !t.closest(".m") && t.closest(".cam .tl[data-room]");
  if (tlc) {  // the timeline (not a marker): the capture's image nearest that moment
    capGoto(tlc.dataset.room, tlAt(tlc, ev.clientX));
    return;
  }
  const b = t.closest("button");
  if (!b) return;
  if (b.dataset.dlgclose) {
    closeJournal();
  } else if (b.dataset.sessdel) {
    askDeleteSession(b.dataset.sessdel);
  } else if (b.dataset.sfilt) {
    sessionFilter = b.dataset.sfilt;
    renderJournal();
  } else if (b.dataset.calls) {
    showCalls(b.dataset.calls.split(","));
  } else if (b.dataset.nav && b.dataset.dir !== "live" && STEP_ALL && capRooms().includes(b.dataset.nav) && !view[b.dataset.nav].cap) {
    // every image, from an event or live: the capture image just before / after that moment
    const room = b.dataset.nav, v = view[room], older = +b.dataset.dir > 0, t0 = v.t, at = t0 || nowS();
    if (!t0 && !older) return;
    lastRoom = room;
    loadCapImages(room, at).then((W) => {
      const i = older ? W.L.findLastIndex((x) => x.t < at) : W.L.findIndex((x) => x.t > at);
      if (i < 0 || v.t !== t0 || v.cap) return;  // none, or the card moved meanwhile
      v.t = 0; v.img = 0; v.imgSet = false; v.cap = { at: W.L[i].t, i };
      renderCams(); syncOthers(room);
    });
  } else if (b.dataset.nav && b.dataset.dir !== "live" && !STEP_ALL && view[b.dataset.nav].cap) {
    // events only, from a capture image: the event before / after it
    const room = b.dataset.nav, v = view[room], older = +b.dataset.dir > 0;
    const nb = adjEventAt(room, v.cap.at, older ? -1 : 1);
    if (nb) { v.cap = null; v.t = nb.t; v.img = 0; v.imgSet = false; renderCams(); syncOthers(room); }
    else if (older && camHist(room).length <= 25) load();  // the oldest one loaded: fetch the older events
  } else if (b.dataset.nav && view[b.dataset.nav].cap) {  // browsing the capture: one image at a time
    const room = b.dataset.nav, v = view[room], cap = v.cap;
    if (b.dataset.dir === "live") { v.cap = null; renderCams(); syncOthers(room); return; }
    lastRoom = room;
    capStep(room, room, { at: cap.at, i: cap.i ?? 0 }, -Number(b.dataset.dir)).then((n) => {
      if (n && view[room].cap === cap) {
        cap.at = n.at; cap.i = n.i;
        if (PLAY.on && PLAY.rooms.includes(room)) PLAY.at = n.at;
        renderCams(); syncOthers(room);
      }
    });
  } else if (b.dataset.nav) {
    const room = b.dataset.nav, hist = [...(S.cameras.find((c) => c.room === room).history || [])].reverse();
    const v = view[room];
    let idx = v.t ? hist.findIndex((h) => h.t === v.t) + 1 : 0;
    idx = b.dataset.dir === "live" ? 0 : Math.max(0, Math.min(hist.length, idx + Number(b.dataset.dir)));
    v.t = idx ? hist[idx - 1].t : 0; v.img = 0; v.imgSet = false;
    renderCams(); syncOthers(room);
    if (idx && hist.length <= 25) load();  // fetch the older events
  } else if (b.dataset.sl) {
    jumpToEvent(b.dataset.ss, b.dataset.sl);
  } else if (b.dataset.tl) {
    const room = b.dataset.tl, v = viewOf(room), t = +b.dataset.t;
    const e = cardOf(room)?.history.find((h) => h.t === t);
    if (e && e.mode === "area" && !zoneOnly(room)) {  // no picture of its own: the capture's image at that moment
      capGoto(room, t);
    } else {
      v.t = v.t === t ? 0 : t; v.img = 0; v.imgSet = false;  // clicking the selected event again goes back to live
      renderCams(); syncOthers(room);
    }
  } else if (b.dataset.priv) {
    const on = b.dataset.on === "true";
    run(`${roomName(b.dataset.priv)} ${on ? "private" : "active"}`, () => svc("privacy", { on, rooms: [b.dataset.priv] }));
  } else if (b.dataset.svc) {
    if (b.dataset.confirm && !confirm(b.dataset.confirm)) return;
    run(b.dataset.label || b.textContent.trim(), () => svc(b.dataset.svc, b.dataset.data ? JSON.parse(b.dataset.data) : {}));
  } else if (b.dataset.closed) {
    const name = label(b.dataset.closed);
    run(`${name} marked closed`, () => svc("mark_closed", { entity: b.dataset.closed }));
  }
});

// ← → on the page (no dialog open, not in a field or on the period bar's handles): the card last clicked steps, as
// its ◀ ▶ do (so they follow the arrows button); a zone without a camera steps through its events.
let keyRoom = null;
document.addEventListener("pointerdown", (ev) => { const c = ev.target.closest?.(".cam[data-room]"); if (c) keyRoom = c.dataset.room; }, true);
document.addEventListener("keydown", (ev) => {
  if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
  if (ev.defaultPrevented || ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey || document.querySelector("dialog[open]")
    || ev.target.closest?.("input, select, textarea, [contenteditable], #ptrack")) return;
  const room = keyRoom || lastRoom, left = ev.key === "ArrowLeft";
  if (!room) return;
  const b = document.querySelector(`.cam[data-room="${room}"] .step.${left ? "prev" : "next"}`);
  if (b) { ev.preventDefault(); if (!b.disabled) b.click(); return; }
  const z = cardOf(room);
  if (!z?.history?.length) return;
  ev.preventDefault();
  const hist = [...z.history].reverse(), v = viewOf(room);  // newest first
  let idx = v.t ? hist.findIndex((h) => h.t === v.t) + 1 : 0;
  idx = Math.max(0, Math.min(hist.length, idx + (left ? 1 : -1)));
  v.t = idx ? hist[idx - 1].t : 0; v.img = 0; v.imgSet = false;
  renderCams();
});
