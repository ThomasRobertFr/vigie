// ---- Settings (Vigie tools): sounds, the loud camera alarm sound, house privacy, the silent alarm and visitor mode
// (Vigie's own flags), the Google Home PIN, then vigie.yaml's settings.
function renderFlags() {  // at each poll
  $("h-sounds").checked = !!S.sounds_on;
  $("h-camera-loud").checked = S.camera_loud !== false;
  $("h-privacy").checked = !!S.house_privacy;
  const quiet = S.quiet?.mode || "off";  // off, the silent alarm, or a visit (silent too)
  const quietUntil = quiet !== "off" && S.quiet.until
    ? `until ${new Date(S.quiet.until * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}` : "";
  $("h-silent").checked = quiet === "silent";
  $("h-silent-until").textContent = quiet === "silent" ? quietUntil : "";
  $("h-visitor").checked = quiet === "visit";
  $("h-visitor-until").textContent = quiet === "visit" ? quietUntil : "";
}
document.querySelectorAll("[data-silent]").forEach((b) => b.onclick = () => {
  const minutes = +b.dataset.silent;
  run(`Silent alarm for ${minutes / 60} h`, () => ws({ type: "vigie/set_quiet", mode: "silent", minutes }));
});
document.querySelectorAll("[data-visitor]").forEach((b) => b.onclick = () => {
  const minutes = +b.dataset.visitor;
  run(`Visitor mode for ${minutes / 60} h`, () => ws({ type: "vigie/set_quiet", mode: "visit", minutes }));
});
$("g-pin-go").onclick = async () => {
  const pin = $("g-pin").value.trim();
  if (!/^\d{4,8}$/.test(pin)) { toast("The PIN must be 4 to 8 digits", true); return; }
  if (!confirm(`Set the Google Home PIN to ${pin}? The old one stops working at once.`)) return;
  $("g-pin-go").disabled = true;
  try {
    const r = await ws({ type: "vigie/google_pin_set", pin });
    $("g-pin").value = "";
    $("g-pin-state").textContent = "(set)";
    toast(r.changed ? "Google Home PIN changed ✓" : "Same PIN: nothing changed");
  } catch (e) {
    toast(`PIN not changed: ${e.message || e}`, true);
  } finally { $("g-pin-go").disabled = false; }
};
$("h-sounds").onchange = (ev) => {
  const on = ev.target.checked;
  if (on && !confirm("Turn sounds on? The sirens will really sound during an alarm.")) { ev.target.checked = false; return; }
  run(on ? "Sounds on" : "Sounds muted", () => ws({ type: "vigie/set_flag", flag: "sounds", on }));
};
$("h-camera-loud").onchange = (ev) => {
  const on = ev.target.checked;
  run(on ? "Camera alarm sound: loud" : "Camera alarm sound: quiet",
      () => ws({ type: "vigie/set_flag", flag: "camera_loud", on }));
};
$("h-privacy").onchange = (ev) => {
  const on = ev.target.checked;
  run(on ? "House privacy on" : "House privacy off",
      () => haSvc("switch", on ? "turn_on" : "turn_off", { entity_id: "switch.vigie_privacy" }));
};
$("h-silent").onchange = (ev) => {
  const on = ev.target.checked;
  run(on ? "Silent alarm on" : "Silent alarm off", () => ws({ type: "vigie/set_quiet", mode: on ? "silent" : "off" }));
};
$("h-visitor").onchange = (ev) => {
  const on = ev.target.checked;
  run(on ? "Visitor mode on" : "Visitor mode off", () => ws({ type: "vigie/set_quiet", mode: on ? "visit" : "off" }));
};

// ---- vigie.yaml settings (Vigie tools): drawn once (on load and after a save), never by the 3 s poll,
// so what is being typed stays. Save writes vigie.yaml (comments kept) and applies the values live.
function renderSettings(res, note = "") {
  document.querySelectorAll(".g-pin-ui").forEach((el) => { el.hidden = !res.google; });
  $("g-pin-state").textContent = res.google_pin_set ? "(set)" : "(not set: Google can't use the alarm)";
  const groups = {};
  for (const x of res.settings) (groups[x.group] = groups[x.group] || []).push(x);
  const unit = (u) => u === "s" ? "s" : esc(u);
  const dur = (x) => x.unit === "s" && x.value >= 120 && x.value % 60 === 0 ? ` <span class="muted small">(${x.value / 60} min)</span>` : "";
  $("yaml-cfg").innerHTML = `<div class="grid">${Object.entries(groups).map(([g, xs]) => `<div class="card"><h3>${esc(g)}</h3>${xs.map((x) =>
    `<label class="num-row"><b class="small">${esc(x.label)}</b><span class="val"><input type="number" data-setting="${esc(x.id)}" data-orig="${x.value}" value="${x.value}" min="${x.lo}" max="${x.hi}" step="${x.step || 1}"> ${unit(x.unit)}${dur(x)}</span>`
    + `<span class="help muted small">${esc(x.help)} <code>${esc(x.id)}</code></span></label>`).join("")}</div>`).join("")}</div>
    <div class="cfg-bar"><button id="cfg-save" disabled>Save to vigie.yaml</button><button id="cfg-reset" disabled>Undo</button>
    <span id="cfg-note" class="small muted">${note || "Saved to vigie.yaml (comments kept) and applied at once, no restart. Every other vigie.yaml setting still needs a restart."}</span></div>`;
}
async function loadSettings(note) {
  try { renderSettings(await ws({ type: "vigie/settings" }), note); }
  catch (e) { $("yaml-cfg").innerHTML = `<span class="err">${esc(e.message || e)}</span>`; }
}
function settingsEdits() {
  const out = {};
  document.querySelectorAll("#yaml-cfg input[data-setting]").forEach((el) => {
    el.classList.toggle("changed", el.value !== el.dataset.orig);
    if (el.value !== el.dataset.orig) out[el.dataset.setting] = Number(el.value);
  });
  const n = Object.keys(out).length;
  if ($("cfg-save")) { $("cfg-save").disabled = !n; $("cfg-reset").disabled = !n; }
  return out;
}
document.addEventListener("input", (ev) => { if (ev.target.matches?.("#yaml-cfg input[data-setting]")) settingsEdits(); });
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest?.("#cfg-save, #cfg-reset");
  if (!b) return;
  if (b.id === "cfg-reset") { loadSettings(); return; }
  const changes = settingsEdits();
  if (!Object.keys(changes).length) return;
  b.disabled = true;
  try {
    const r = await ws({ type: "vigie/settings_set", changes });
    renderSettings(r, `Saved and applied: ${r.changed.map(esc).join(", ") || "nothing changed"}.`
      + (r.restart_needed ? " vigie.yaml has other changes that need a restart." : ""));
    toast("Settings saved ✓");
  } catch (e) {
    b.disabled = false;
    $("cfg-note").innerHTML = `<span class="err">Not saved: ${esc(e.message || e)}</span>`;
  }
});
if (VIEW === "tools") loadSettings();
