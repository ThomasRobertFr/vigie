// ---- Zoom into a picture: the viewer's (#zoom-pz holds #zoom-img) and each camera card's (.cam .view > img).
// Pinch with two fingers, drag with one finger while zoomed; with a mouse, ctrl + wheel (a trackpad's pinch) and a
// drag. The viewer also zooms ×2.5 where double-tapped (again: back to the whole picture), or double-clicked; a card
// doesn't: its tap opens the viewer. A ×N button over the picture goes back to the whole picture.
// The zoom stays while the same camera's pictures change (live, the film, ← → / ◀ ▶ between events and captures:
// the same spot, image after image). The viewer starts on the whole picture with another camera or once closed; a
// card keeps its zoom across the page's redraws (renderCams calls pzCards). While zoomed a drag pans, so the swipes
// stop stepping (viewer.js asks pzZoomedAt); the arrow buttons still step.
// On a phone held upright a wide picture is a thin strip: once a gesture ends, the viewer's box grows down to the
// zoom's height (the picture's height × the zoom), at most the screen below it, and shrinks back with the zoom. Never
// during a gesture: the picture stays under the fingers. A card keeps its size.
//
// A target T: {box, img, st, viewer}; st = {s, x, y}: the scale and translation (px, transform-origin 0 0) of the img
// at the box's top left. The viewer's st is PZ (with key: what it zooms); a card's is PZC[room].
const PZ = { s: 1, x: 0, y: 0, key: null };
const PZC = {};
const PZ_MAX = 8, PZ_TAP = 2.5;
const pzBox = $("zoom-pz"), pzImg = $("zoom-img"), pzBtn = $("zoom-pzreset");
const PZV = { box: pzBox, img: pzImg, st: PZ, viewer: true };
const pzOn = (st = PZ) => st.s > 1.01;
pzImg.draggable = false;  // a mouse drag pans, it doesn't carry the picture away
function pzCardT(view) {  // a card's picture as a target (none while it shows no picture)
  const img = view?.querySelector(":scope > img"), room = view?.closest(".cam")?.dataset.room;
  if (!img || !room) return null;
  img.draggable = false;
  return { box: view, img, st: PZC[room] || (PZC[room] = { s: 1, x: 0, y: 0 }), viewer: false };
}
function pzTarget(el) {  // the zoomable picture under an element
  if (!el?.closest) return null;
  if (el.closest("#zoom-pz")) return PZV;
  const v = el.closest(".cam .view");
  return v ? pzCardT(v) : null;
}
function pzZoomedAt(el) { const T = pzTarget(el); return !!T && pzOn(T.st); }  // viewer.js: no swipe-stepping there
function pzContent(T) {  // the box (w, h) and the picture's displayed rectangle at ×1 (object-fit: contain may leave
  // bands in the img, cover crops it)
  const w = T.box.clientWidth, h = T.box.clientHeight, iw = T.img.clientWidth, ih = T.img.clientHeight;
  const nw = T.img.naturalWidth, nh = T.img.naturalHeight;
  if (!nw || !nh || !iw || !ih) return { w, h, ox: 0, oy: 0, cw: iw || w, ch: ih || h };
  const k = (getComputedStyle(T.img).objectFit === "cover" ? Math.max : Math.min)(iw / nw, ih / nh), cw = nw * k, ch = nh * k;
  return { w, h, ox: (iw - cw) / 2, oy: (ih - ch) / 2, cw, ch };
}
function pzClamp(T) {  // the picture covers the box where it can, centred where it can't; no panning past its edges
  const c = pzContent(T), st = T.st, s = st.s;
  const fit = (t, box, o, len) => s * len <= box ? (box - s * len) / 2 - o * s : Math.min(-o * s, Math.max(box - (o + len) * s, t));
  st.x = fit(st.x, c.w, c.ox, c.cw); st.y = fit(st.y, c.h, c.oy, c.ch);
}
const pzTall = matchMedia("(max-aspect-ratio: 3/4)");  // a phone held upright (the viewer's own layout switch, panel.css)
function pzGrow() {  // the viewer box's height for the zoom: grown when zoomed upright, else the picture's own
  const ih = pzImg.offsetHeight;
  let H = 0;
  if (pzOn() && pzTall.matches && ih) {
    const room = Math.min(innerHeight * 0.72, innerHeight - pzBox.getBoundingClientRect().top - 12);
    H = Math.min(Math.max(ih, room), PZ.s * ih);
  }
  pzBox.style.height = H > ih + 4 ? `${Math.round(H)}px` : "";
}
function pzButton(T) {  // the ×N button: the viewer's is in the page; a card's is made when needed (the card's markup
  // stays the same, so a zoom doesn't redraw it)
  if (T.viewer) return pzBtn;
  let b = T.box.querySelector(":scope > .zpzreset");
  if (!b && pzOn(T.st)) {
    b = document.createElement("button");
    b.className = "zpzreset"; b.title = "Whole picture";
    b.innerHTML = `${ic("magnify-minus-outline")} ×1`;
    T.box.append(b);
  }
  return b;
}
function pzApply(T = PZV, anim = false) {
  const st = T.st, on = pzOn(st);
  if (!on) { st.s = 1; st.x = 0; st.y = 0; }
  if (T.viewer && !pzPtrs.size) pzGrow();  // (not during a gesture)
  if (on) pzClamp(T);
  T.img.classList.toggle("pz-anim", anim); T.box.classList.toggle("pz-anim", anim);
  T.img.style.transform = on ? `translate(${st.x}px, ${st.y}px) scale(${st.s})` : "";
  T.box.classList.toggle("pzon", on);
  const b = pzButton(T);
  if (b) { b.hidden = !on; b.lastChild.textContent = ` ×${st.s < 9.95 ? st.s.toFixed(1) : Math.round(st.s)}`; }
}
function pzZoomAt(s, mx, my, anim = false, T = PZV) {  // to scale s, the point (mx, my) of the box staying where it is
  const st = T.st;
  s = Math.max(1, Math.min(PZ_MAX, s));
  const px = (mx - st.x) / st.s, py = (my - st.y) / st.s;
  st.x = mx - px * s; st.y = my - py * s; st.s = s;
  pzApply(T, anim);
}
function pzReset(key = PZ.key, anim = false) { PZ.s = 1; PZ.key = key; pzApply(PZV, anim); }  // the viewer's
function pzFollow(it) {  // viewer.js, each picture shown: the zoom stays on the same camera, else the whole picture
  const key = Z.room || it.src;
  if (key !== PZ.key) pzReset(key); else pzApply();
}
function pzCards() {  // renderCams, after a redraw: each zoomed card's zoom on its (maybe new) picture
  for (const room of Object.keys(PZC)) {
    if (!pzOn(PZC[room])) continue;
    const T = pzCardT(document.querySelector(`.cam[data-room="${room}"] .view`));
    if (T && pzT !== T.box) pzApply(T);
  }
}
const pzAt = (T, ev) => { const r = T.box.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
const pzPtrs = new Map();  // the pointers down on the picture: id -> [x, y] in the box
const pzDown = new Map();  // and where each went down (a tap moves less than 10 px)
let pzT = null, pzCur = null;  // the box and the target of the gesture going on
let pzG = null, pzTap = null, pzDragged = 0, pzType = "";  // the gesture; the last tap (a double-tap); when a drag ended; the last pointer's type
function pzStart() {  // the gesture from the pointers down now: a pinch (two), a pan (one, zoomed), or nothing
  const p = [...pzPtrs.values()], st = pzCur.st;
  if (p.length >= 2) {
    const [a, b] = p;
    pzG = { pinch: true, d: Math.hypot(a[0] - b[0], a[1] - b[1]) || 1, mx: (a[0] + b[0]) / 2, my: (a[1] + b[1]) / 2, s: st.s, x: st.x, y: st.y };
  } else if (p.length === 1 && pzOn(st)) pzG = { pinch: false, px: p[0][0], py: p[0][1], x: st.x, y: st.y, moved: false };
  else pzG = null;
}
document.addEventListener("pointerdown", (ev) => {
  const T = pzTarget(ev.target);
  if (!T) return;
  pzType = ev.pointerType;
  if (ev.target.closest("button, a") || (ev.pointerType === "mouse" && (ev.button !== 0 || !pzOn(T.st)))) return;  // a mouse: only to drag the zoomed picture
  if (pzPtrs.size && pzT !== T.box) return;  // one picture at a time
  pzT = T.box; pzCur = T;
  pzPtrs.set(ev.pointerId, pzAt(T, ev)); pzDown.set(ev.pointerId, pzAt(T, ev));
  try { T.box.setPointerCapture(ev.pointerId); } catch (_) {}
  pzStart();
});
document.addEventListener("pointermove", (ev) => {
  if (!pzPtrs.has(ev.pointerId)) return;
  const T = pzCur;
  pzPtrs.set(ev.pointerId, pzAt(T, ev));
  const g = pzG; if (!g) return;
  const p = [...pzPtrs.values()], st = T.st;
  if (g.pinch && p.length >= 2) {
    const [a, b] = p, d = Math.hypot(a[0] - b[0], a[1] - b[1]), mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2;
    const s = Math.max(1, Math.min(PZ_MAX, g.s * d / g.d));
    const px = (g.mx - g.x) / g.s, py = (g.my - g.y) / g.s;  // the picture's point under the fingers at the start follows them
    st.s = s; st.x = mx - px * s; st.y = my - py * s;
    pzApply(T);
  } else if (!g.pinch) {
    const dx = p[0][0] - g.px, dy = p[0][1] - g.py;
    if (!g.moved && Math.hypot(dx, dy) < 6) return;
    g.moved = true; st.x = g.x + dx; st.y = g.y + dy;
    pzApply(T);
  }
});
function pzEnd(ev) {
  if (!pzPtrs.has(ev.pointerId)) return;
  const T = pzCur, at = pzPtrs.get(ev.pointerId), at0 = pzDown.get(ev.pointerId), g = pzG;
  pzPtrs.delete(ev.pointerId); pzDown.delete(ev.pointerId);
  if (g && (g.pinch || g.moved)) pzDragged = Date.now();
  if (T.viewer && ev.type === "pointerup" && ev.pointerType !== "mouse" && !pzPtrs.size && !(g && (g.pinch || g.moved))
      && Math.hypot(at[0] - at0[0], at[1] - at0[1]) < 10) {  // a tap on the viewer's picture: the second one of a double-tap?
    const now = Date.now(), t = pzTap;
    if (t && now - t.t < 300 && Math.hypot(at[0] - t.x, at[1] - t.y) < 30) {
      pzTap = null;
      if (pzOn()) pzReset(PZ.key, true); else pzZoomAt(PZ_TAP, at[0], at[1], true);
    } else pzTap = { t: now, x: at[0], y: at[1] };
  }
  if (g?.pinch && !pzPtrs.size && T.st.s < 1.1) T.st.s = 1;  // pinched (nearly) back out: the whole picture
  pzStart();  // one finger left after a pinch: it pans on
  if (!pzPtrs.size) { pzT = null; if (g) pzApply(T, true); }  // the gesture's over (the viewer's box to the zoom's height)
}
document.addEventListener("pointerup", pzEnd);
document.addEventListener("pointercancel", pzEnd);
pzBox.addEventListener("dblclick", (ev) => {  // a mouse, in the viewer (taps are handled above)
  if (ev.target.closest("button") || pzType !== "mouse") return;  // (Android also sends one after a double-tap: already done)
  const [x, y] = pzAt(PZV, ev);
  if (pzOn()) pzReset(PZ.key, true); else pzZoomAt(PZ_TAP, x, y, true);
});
document.addEventListener("wheel", (ev) => {  // ctrl + wheel, or a trackpad's pinch (sent as ctrl + wheel)
  const T = ev.ctrlKey && pzTarget(ev.target);
  if (!T) return;
  ev.preventDefault();
  const [x, y] = pzAt(T, ev);
  pzZoomAt(T.st.s * Math.exp(-ev.deltaY * 0.01), x, y, false, T);
}, { passive: false });
document.addEventListener("touchmove", (ev) => { if (pzG) ev.preventDefault(); }, { passive: false });  // (Safari: no page zoom or scroll under the gesture)
document.addEventListener("click", (ev) => {  // the ×N button; a drag isn't a click (a card's would open the viewer)
  const b = ev.target.closest?.(".zpzreset");
  if (b) {
    ev.stopPropagation();
    const T = pzTarget(b);
    if (T?.viewer) pzReset(PZ.key, true); else if (T) { T.st.s = 1; pzApply(T, true); }
    return;
  }
  if (Date.now() - pzDragged < 400 && pzTarget(ev.target)) { ev.stopPropagation(); ev.preventDefault(); }
}, true);
document.addEventListener("load", (ev) => {  // another picture (SD / HD, the next live image): the same scale, kept inside it
  const T = ev.target.tagName === "IMG" && pzTarget(ev.target);
  if (T && T.img === ev.target && pzOn(T.st)) pzApply(T);
}, true);
window.addEventListener("resize", () => { pzApply(); pzCards(); });
