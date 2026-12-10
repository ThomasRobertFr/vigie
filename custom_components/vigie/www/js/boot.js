// ---- Start: the first vigie/state, then every 3 s (and at each vigie_event), the live images pushed while the
// page is visible, the 1 s ticker of ages and countdowns.

// One request at a time: a call made while one is in flight (poll, event, click) asks for one more
// round, built from the state at that moment. The answer in flight is still shown unless what it asked
// for changed meanwhile (another session, another window): so answers never arrive out of order, and a
// stream of events during an alarm never leaves the page without an answer to show.
let loading = null, loadAgain = false;
function load() {
  if (loading) { loadAgain = true; return loading; }
  loading = (async () => {
    try {
      do { loadAgain = false; await loadOnce(); } while (loadAgain);
    } finally { loading = null; }
  })();
  return loading;
}
function stateParams() {
  const sessionId = journalTab === "system" ? "system" : selectedSession;
  const browse = Object.keys(view).filter((r) => view[r].t);
  if ($("zoom").open && Z.room && Z.evT && !browse.includes(Z.room)) browse.push(Z.room);  // the viewer browses that camera's past
  // Period mode: every event of what the period bar may show (its ticks too), rounded to 10 min so the
  // request stays the same while the bar is still. Else the last hours.
  const pr = periodFetchRange();
  return { history: 25,
    ...(browse.length ? { browse } : {}),
    ...(pr ? { since: pr.since, ...(pr.until ? { until: pr.until } : {}) } : {}),
    ...(sessionId ? { session_id: sessionId } : {}) };
}
const paramsKey = (p) => JSON.stringify(p);
async function loadOnce() {
  try {
    // 25 events per camera while on live images (polled every 3 s); all of them for a camera whose past
    // is being browsed (only that one); in period mode, every event since the start of the period bar
    imgTick = Date.now();  // each poll (3 s) asks the live cameras for a new image
    const params = stateParams();
    const res = await ws({ type: "vigie/state", ...params });
    if (loadAgain && paramsKey(stateParams()) !== paramsKey(params)) return;  // asked for something else meanwhile
    S = res;
    showFeatures(S.config || {});
    $("error").textContent = "";
    fillSelects();
    render();
  } catch (e) { $("error").textContent = "Error: " + (e.message || e); }
}

let eventLoadTimer = null;
(async () => {
  await load();
  try {
    const conn = await hassConn();
    // The connection is the frontend's and outlives this iframe: unsubscribe when the page goes away,
    // or every visit to the panel leaves one more subscription (and the old page alive) behind.
    const unsub = await conn.subscribeEvents(() => {
      clearTimeout(eventLoadTimer);
      eventLoadTimer = setTimeout(load, 250);
    }, "vigie_event");
    addEventListener("pagehide", () => { try { unsub(); } catch (_) {} }, { once: true });
  } catch (_) {}
  liveSubscribe(!document.hidden);
  addEventListener("pagehide", () => liveSubscribe(false), { once: true });
  document.addEventListener("visibilitychange", () => liveSubscribe(!document.hidden));
  setInterval(() => { if (!document.hidden) load(); }, 3000);
  setInterval(() => { if (!document.hidden) tickAgo();
    document.querySelectorAll("[data-left]").forEach((el) => { const x = +el.dataset.left - Date.now() / 1000; el.textContent = el.dataset.fmt === "clock" ? clock(x) : dur(x); }); }, 1000);
})();
