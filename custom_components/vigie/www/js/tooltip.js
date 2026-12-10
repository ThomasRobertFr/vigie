// ---- Tooltips: an element's data-tip (HTML) in a popup under it; data-tipid finds it again after a redraw.
const tip = $("tip"); let tipEl = null;
function showTip(el) {
  tipEl = el; tip.innerHTML = el.dataset.tip; tip.hidden = false;
  const r = el.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight;
  tip.style.left = Math.max(6, Math.min(innerWidth - w - 6, r.left + r.width / 2 - w / 2)) + "px";
  tip.style.top = (r.bottom + h + 10 < innerHeight ? r.bottom + 8 : Math.max(6, r.top - h - 8)) + "px";
}
// A touch screen: a tap is also a hover that never ends (the tip would stay until the next tap). So after a touch,
// a button shows none (it only names what the tap just did) and the rest (a marker's details) go after 3 s.
let touchAt = 0, tipTimer = 0;
document.addEventListener("pointerdown", (ev) => { touchAt = ev.pointerType === "touch" ? Date.now() : 0; }, true);
function hideTip() { clearTimeout(tipTimer); tip.hidden = true; tipEl = null; }
document.addEventListener("mouseover", (ev) => {
  const el = ev.target.closest?.("[data-tip]");
  if (el && Date.now() - touchAt < 1500) {
    if (el.closest("button, [role=slider]")) hideTip();
    else { showTip(el); clearTimeout(tipTimer); tipTimer = setTimeout(hideTip, 3000); }
  } else if (el) showTip(el);
  const m = ev.target.closest?.(".cam .tl .m, #zoom .ptrack .zm");  // a click is likely: have its picture signed
  if (m && S) {
    const e = cardOf(m.dataset.tl || Z.room)?.history.find((h) => String(h.t) === (m.dataset.t || m.dataset.zt));
    if (e) { const { files, def } = evFiles(e); signedNow(files[def], false); }
  }
});
document.addEventListener("mouseout", (ev) => { if (ev.target.closest?.("[data-tip]")) hideTip(); });
function keepTip() {  // the cards are redrawn every 3 s: re-attach (and refresh) the popup to the new element
  if (!tipEl) return;
  const el = [...document.querySelectorAll("[data-tipid]")].find((x) => x.dataset.tipid === tipEl.dataset.tipid);
  if (el && el.matches(":hover")) showTip(el); else { tip.hidden = true; tipEl = null; }
}
