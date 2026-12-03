/* StatSphere web client: a visual front end over the StatSphere REST API.
   Every panel is tagged with the database that answers it, and every request
   is recorded in the Query log with the engines it touched. */

const DEFAULT_API = location.protocol.startsWith("http") && location.port === "8085"
  ? location.origin : "http://localhost:8085";
let API = localStorage.getItem("ss_api") || DEFAULT_API;

const DB_LABEL = { cassandra: "Cassandra", mongo: "MongoDB", dgraph: "Dgraph", chroma: "ChromaDB", ollama: "Ollama" };
const MARKET_LABEL = { "1X2": "Match result", OU_2_5: "Over/Under 2.5", BTTS: "Both teams score" };

const state = {
  user: JSON.parse(localStorage.getItem("ss_user") || "null"),
  matches: [],
  matchFilter: "",
  current: null,          // match document being shown
  matchTab: "overview",
  poll: null,
  slip: [],
  socialUser: null,
};

/* ---------- helpers ---------- */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const h = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, d = 2) => (v === null || v === undefined || isNaN(v) ? "–" : Number(v).toFixed(d));
const pct = (v) => (v === null || v === undefined ? "–" : (Number(v) * 100).toFixed(1) + "%");
const money = (v) => (v === null || v === undefined ? "–" : Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const dbBadge = (k) => `<span class="db ${k}">${DB_LABEL[k]}</span>`;
const fmtDate = (s) => (s ? new Date(s).toLocaleString(undefined, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "–");
const fmtDay = (s) => (s ? new Date(s).toLocaleDateString(undefined, { day: "2-digit", month: "short", year: "numeric" }) : "–");
const spinner = (t = "Loading…") => `<div class="spinner">${h(t)}</div>`;
const errBox = (e) => `<div class="err-box">${h(e.message || e)}</div>`;
const todayISO = () => new Date().toISOString().slice(0, 10);

function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = "toast " + kind;
  el.textContent = msg;
  $("#toast").appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

/* Which engines does a route touch? Used by the Query log. */
function enginesFor(method, path) {
  const p = path.split("?")[0];
  if (p === "/ask") return ["chroma", "ollama", "mongo"];
  if (/^\/search\/semantic|\/similar$|^\/admin\/notes/.test(p)) return ["chroma"];
  if (method === "POST" && p === "/betslips") return ["mongo", "cassandra", "dgraph"];
  if (method === "POST" && p === "/users") return ["mongo", "dgraph", "cassandra"];
  if (/\/replay\//.test(p)) return ["cassandra", "mongo"];
  if (/\/(live|events|stats|shots|odds.*|predictions\/feed|activity)$|^\/scoreboard/.test(p)) return ["cassandra"];
  if (/\/(network.*|suggestions|feed|follow\/.*|path\/.*|likes|comments|social)$/.test(p)) return ["dgraph"];
  return ["mongo"];
}

async function api(method, path, body) {
  const t0 = performance.now();
  let res, data, error;
  try {
    res = await fetch(API + path, {
      method, headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
    const text = await res.text();
    data = text ? JSON.parse(text) : null;
    if (!res.ok) error = new Error((data && (data.description || data.title)) || `HTTP ${res.status}`);
  } catch (e) {
    error = new Error(`Cannot reach the API at ${API}. Is "python -m statsphere.api" running?`);
  }
  logCall(method, path, res ? res.status : "ERR", performance.now() - t0, !!error);
  if (error) throw error;
  return data;
}
const GET = (p) => api("GET", p);
const POST = (p, b) => api("POST", p, b || {});

/* ---------- query log ---------- */
let logN = 0;
function logCall(method, path, status, ms, failed) {
  logN++;
  $("#logCount").textContent = logN;
  const el = document.createElement("div");
  el.className = "log-entry" + (failed ? " err" : "");
  el.innerHTML = `<div class="l1"><span class="method">${method}</span><span class="path">${h(path)}</span>
    <span class="ms">${status} · ${ms.toFixed(0)} ms</span></div>
    <div class="row wrap">${enginesFor(method, path).map(dbBadge).join("")}</div>`;
  $("#logList").prepend(el);
  while ($("#logList").children.length > 200) $("#logList").lastChild.remove();
}
$("#toggleLog").onclick = () => $("#logPanel").classList.toggle("hidden");
$("#logClear").onclick = () => { $("#logList").innerHTML = ""; logN = 0; $("#logCount").textContent = 0; };

/* ---------- navigation ---------- */
const loaders = {};
function show(view) {
  $$("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + view));
  if (view !== "matches") stopPolling();
  (loaders[view] || (() => {}))();
  location.hash = view;
}
$$("#tabs button").forEach((b) => (b.onclick = () => show(b.dataset.view)));

function setUser(u) {
  state.user = u ? { _id: u._id, username: u.username, display_name: u.display_name } : null;
  localStorage.setItem("ss_user", JSON.stringify(state.user));
  $("#sessionUser").innerHTML = state.user
    ? `@${h(state.user.username)} <button class="ghost small" id="logoutBtn">Log out</button>` : "Not logged in";
  const lb = $("#logoutBtn");
  if (lb) lb.onclick = () => { setUser(null); show("me"); };
}

/* ---------- OVERVIEW ---------- */
const ENGINES = [
  { k: "mongo", label: "MongoDB", role: "Catalog, users, bet slips", probe: () => GET("/competitions") },
  { k: "cassandra", label: "Cassandra", role: "Live events, odds, feeds", probe: () => GET("/scoreboard?date=" + todayISO()) },
  { k: "dgraph", label: "Dgraph", role: "Follows, likes, picks graph", probe: async () => {
      const id = state.user ? state.user._id : (await GET("/users?username=alex_lnd"))._id;
      return GET(`/users/${id}/network`);
    } },
  { k: "chroma", label: "ChromaDB", role: "Embeddings for RAG", probe: () => GET("/search/semantic?q=goal&n=1") },
];

loaders.overview = async () => {
  $("#health").innerHTML = ENGINES.map((e) => `
    <div class="card health" style="--c: var(--${e.k})" id="hc-${e.k}">
      <div class="card-head"><h3>${e.label}</h3></div>
      <div class="state wait">checking…</div>
      <div class="muted small">${e.role}</div>
    </div>`).join("");
  ENGINES.forEach(async (e) => {
    const t0 = performance.now();
    const el = $(`#hc-${e.k} .state`);
    try { await e.probe(); el.className = "state ok"; el.textContent = `● OK · ${(performance.now() - t0).toFixed(0)} ms`; }
    catch (err) { el.className = "state fail"; el.textContent = "● Down"; el.title = err.message; }
  });
  $("#archDiagram").innerHTML = archSVG();
  loadDataset();
  loadScoreboard();
};

function archSVG() {
  const box = (x, y, w, hh, k, title, lines) => `
    <g><rect x="${x}" y="${y}" width="${w}" height="${hh}" rx="10" fill="var(--panel-2)" stroke="var(--${k})" stroke-width="1.5"/>
    <text x="${x + 12}" y="${y + 22}" style="fill:var(--${k});font-weight:700;font-size:13px">${title}</text>
    ${lines.map((l, i) => `<text x="${x + 12}" y="${y + 42 + i * 15}" style="fill:var(--text);font-size:11px">${l}</text>`).join("")}</g>`;
  const dbs = [
    ["mongo", "MongoDB · documents", ["users, matches, teams, players", "betslips, competitions", "$jsonSchema + compound indexes", "$facet / $lookup aggregations"]],
    ["cassandra", "Cassandra · wide column", ["events_by_match, events_by_match_type", "match_state, team_stats (counters)", "odds_by_match_market, scoreboard_by_date", "predictions_by_match (hour bucket)"]],
    ["dgraph", "Dgraph · graph", ["User -follows-> User", "User -made-> Prediction -has_pick-> Pick", "Pick -on_match-> Match, likes, Comment", "@reverse, @upsert, count, @groupby"]],
    ["chroma", "ChromaDB · vectors", ["match_reports, player_profiles", "analyst_notes", "all-MiniLM-L6-v2, cosine", "→ Ollama llama3.2:3b (RAG)"]],
  ];
  const y0 = 12, bh = 100, gap = 12;
  let s = `<svg viewBox="0 0 1000 ${dbs.length * (bh + gap) + 10}" style="width:100%;height:auto">
    <defs><marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0L10,5L0,10z" fill="var(--muted)"/></marker></defs>`;
  const midY = y0 + (dbs.length * (bh + gap)) / 2 - 40;
  s += box(10, midY, 190, 70, "accent", "Clients", ["This web page", "CLI · pytest suite"]);
  s += box(270, midY - 20, 220, 110, "accent", "Falcon REST API :8085", ["services/ business rules", "cross-DB writes with", "sync_outbox retries", "replay engine + finalizer"]);
  s += `<line x1="200" y1="${midY + 35}" x2="268" y2="${midY + 35}" stroke="var(--muted)" marker-end="url(#ar)"/>`;
  dbs.forEach(([k, t, lines], i) => {
    const y = y0 + i * (bh + gap);
    s += box(620, y, 360, bh, k, t, lines);
    s += `<path d="M490,${midY + 35} C555,${midY + 35} 555,${y + bh / 2} 618,${y + bh / 2}" fill="none" stroke="var(--${k})" stroke-width="1.5" marker-end="url(#ar)"/>`;
  });
  return s.replace(/var\(--accent\)/g, "#4ea1ff") + "</svg>";
}

async function loadDataset() {
  const el = $("#datasetStats");
  el.innerHTML = spinner();
  try {
    const [comps, matches] = await Promise.all([GET("/competitions"), GET("/matches")]);
    state.matches = matches;
    const by = (s) => matches.filter((m) => m.status === s).length;
    const teams = new Set(matches.flatMap((m) => [m.home_team.team_id, m.away_team.team_id]));
    const c = comps[0] || {};
    el.innerHTML = `
      <div class="kpi"><b>${matches.length}</b><span>matches · ${h(c.name || "")} ${h(c.season_name || "")}</span></div>
      <div class="kpi"><b>${by("finished")}</b><span>finished</span></div>
      <div class="kpi"><b>${by("scheduled")}</b><span>scheduled (replayable)</span></div>
      <div class="kpi"><b>${by("live") + by("paused")}</b><span>live now</span></div>
      <div class="kpi"><b>${teams.size}</b><span>teams</span></div>`;
  } catch (e) { el.innerHTML = errBox(e); }
}

async function loadScoreboard() {
  const el = $("#scoreboard");
  el.innerHTML = spinner();
  try {
    const rows = await GET("/scoreboard?date=" + todayISO());
    el.innerHTML = rows.length ? `<table><tr><th>Kick-off</th><th>Match</th><th class="num">Score</th><th>Status</th></tr>
      ${rows.map((r) => `<tr class="click" data-id="${h(r.match_id)}"><td>${fmtDate(r.kickoff)}</td>
        <td>${h(r.home_team)} – ${h(r.away_team)}</td><td class="num">${r.home_score ?? 0}:${r.away_score ?? 0}</td>
        <td><span class="status ${h(r.status)}">${h(r.status)}</span> ${r.minute ? r.minute + "'" : ""}</td></tr>`).join("")}</table>`
      : `<div class="muted">No matches on ${todayISO()}.</div>`;
    $$("#scoreboard tr.click").forEach((tr) => (tr.onclick = () => openMatch(tr.dataset.id)));
  } catch (e) { el.innerHTML = errBox(e); }
}

/* ---------- MATCHES ---------- */
loaders.matches = () => loadMatchList();
$$("#view-matches .chip").forEach((c) => (c.onclick = () => {
  $$("#view-matches .chip").forEach((x) => x.classList.remove("active"));
  c.classList.add("active");
  state.matchFilter = c.dataset.status;
  loadMatchList();
}));

async function loadMatchList() {
  const el = $("#matchList");
  el.innerHTML = spinner();
  try {
    const list = await GET("/matches" + (state.matchFilter ? "?status=" + state.matchFilter : ""));
    if (!state.matchFilter) state.matches = list;
    el.innerHTML = list.map((m) => {
      const fs = m.final_stats;
      return `<div class="match-item ${state.current && state.current._id === m._id ? "active" : ""}" data-id="${h(m._id)}">
        <div class="teams"><span>${h(m.home_team.name)}</span><b>${fs ? fs.home_score : ""}</b></div>
        <div class="teams"><span>${h(m.away_team.name)}</span><b>${fs ? fs.away_score : ""}</b></div>
        <div class="meta"><span>MW ${h(m.matchweek ?? "–")} · ${fmtDate(m.kickoff)}</span><span class="status ${h(m.status)}">${h(m.status)}</span></div>
      </div>`;
    }).join("") || `<div class="muted">No matches.</div>`;
    $$(".match-item", el).forEach((it) => (it.onclick = () => openMatch(it.dataset.id)));
  } catch (e) { el.innerHTML = errBox(e); }
}

async function openMatch(id, tab) {
  if (!$("#view-matches").classList.contains("active")) show("matches");
  stopPolling();
  $$(".match-item").forEach((x) => x.classList.toggle("active", x.dataset.id === id));
  const el = $("#matchDetail");
  el.innerHTML = spinner("Loading match…");
  try {
    const qs = state.user ? `?user_id=${state.user._id}&device=web` : "";
    state.current = await GET(`/matches/${id}${qs}`);
  } catch (e) { el.innerHTML = errBox(e); return; }
  state.matchTab = tab || (["live", "paused"].includes(state.current.status) ? "live" : "overview");
  renderMatchShell();
}

function renderMatchShell() {
  const m = state.current;
  const fs = m.final_stats;
  $("#matchDetail").innerHTML = `
    <div class="card">
      <div class="hero">
        <div class="team home">${h(m.home_team.name)}</div>
        <div><div class="score" id="heroScore">${fs ? `${fs.home_score}:${fs.away_score}` : "–:–"}</div>
             <div class="clock" id="heroClock"><span class="status ${h(m.status)}">${h(m.status)}</span></div></div>
        <div class="team away">${h(m.away_team.name)}</div>
      </div>
      <div class="muted small" style="text-align:center">${h(m.competition?.name)} · Matchweek ${h(m.matchweek ?? "–")} ·
        ${fmtDate(m.kickoff)} · ${h(m.venue || "")} · Referee ${h(m.referee || "–")} · id <code>${h(m._id)}</code></div>
      <div class="subtabs">
        <button data-t="overview">Match document ${dbBadge("mongo")}</button>
        <button data-t="live">Live center ${dbBadge("cassandra")}</button>
        <button data-t="community">Predictions ${dbBadge("cassandra")}${dbBadge("dgraph")}</button>
        <button data-t="similar">Similar matches ${dbBadge("chroma")}</button>
      </div>
    </div>
    <div id="matchBody" class="detail-pane"></div>`;
  $$("#matchDetail .subtabs button").forEach((b) => (b.onclick = () => { state.matchTab = b.dataset.t; renderMatchTab(); }));
  renderMatchTab();
}

function renderMatchTab() {
  stopPolling();
  $$("#matchDetail .subtabs button").forEach((b) => b.classList.toggle("active", b.dataset.t === state.matchTab));
  ({ overview: tabOverview, live: tabLive, community: tabCommunity, similar: tabSimilar })[state.matchTab]();
}

/* -- match document (MongoDB) -- */
function tabOverview() {
  const m = state.current;
  const open = m.status === "scheduled";
  const markets = (m.markets || []).map((mk) => `
    <div class="market"><h4>${h(MARKET_LABEL[mk.k] || mk.k)} <code>${h(mk.k)}</code></h4>
      <div class="odds-row">${mk.selections.map((s) => `
        <button class="odd ${inSlip(m._id, mk.k, s.sel) ? "picked" : ""}" ${open ? "" : "disabled"}
          data-k="${h(mk.k)}" data-s="${h(s.sel)}" data-o="${s.odds}">
          <small>${h(s.sel)}</small><b>${num(s.odds)}</b></button>`).join("")}</div></div>`).join("");
  const side = (arr) => `<ul>${(arr || []).sort((a, b) => b.starter - a.starter).map((p) => `
      <li class="${p.starter ? "" : "bench"}"><span class="num">${h(p.jersey ?? "")}</span>
      <a data-player="${h(p.player_id)}">${h(p.name)}</a><span class="muted small">${h(p.position || "")}</span></li>`).join("")}</ul>`;
  const fs = m.final_stats;
  $("#matchBody").innerHTML = `
    <div class="card">
      <div class="card-head"><h2>Pre-match odds</h2>${dbBadge("mongo")}
        <span class="muted small">${open ? "Click a price to add it to your bet slip" : "Predictions are closed for this match"}</span></div>
      <div class="markets">${markets}</div>
    </div>
    ${fs ? `<div class="card"><div class="card-head"><h2>Final stats (embedded <code>final_stats</code>)</h2>${dbBadge("mongo")}</div>
      ${statBars(fs.home, fs.away)}</div>` : ""}
    <div class="card">
      <div class="card-head"><h2>Line-ups (embedded in the match document)</h2>${dbBadge("mongo")}</div>
      <div class="lineups"><div><h3 style="color:var(--home)">${h(m.home_team.name)}</h3>${side(m.lineups?.home)}</div>
        <div><h3 style="color:var(--away)">${h(m.away_team.name)}</h3>${side(m.lineups?.away)}</div></div>
      <div id="playerBox"></div>
      <details class="query"><summary>Raw MongoDB document</summary><pre>${h(JSON.stringify(m, null, 2))}</pre></details>
    </div>`;
  $$("#matchBody .odd").forEach((b) => (b.onclick = () => toggleLeg(m, b.dataset.k, b.dataset.s, +b.dataset.o)));
  $$("#matchBody [data-player]").forEach((a) => (a.onclick = () => showPlayer(a.dataset.player)));
}

async function showPlayer(pid) {
  const el = $("#playerBox");
  el.innerHTML = spinner();
  try {
    const [p, ev] = await Promise.all([GET(`/players/${pid}`), GET(`/players/${pid}/events?limit=40`)]);
    const season = (p.season_stats || [])[0] || {};
    el.innerHTML = `<div class="card" style="background:var(--panel-2)">
      <div class="card-head"><h3>${h(p.name)} · ${h(p.position || "")} · ${h(p.team_name)}</h3>${dbBadge("mongo")}${dbBadge("cassandra")}</div>
      <div class="kpis">${Object.entries(season).filter(([, v]) => typeof v === "number")
        .map(([k, v]) => `<div class="kpi"><b>${Number.isInteger(v) ? v : num(v)}</b><span>${h(k)}</span></div>`).join("")}</div>
      <div class="muted small">Last events from <code>events_by_player_season</code> (partition = player_id + season_id, newest match first):</div>
      <div class="scroll"><table><tr><th>Date</th><th>Opponent</th><th>Min</th><th>Event</th><th>Outcome</th><th class="num">xG</th></tr>
      ${ev.map((e) => `<tr><td>${h(e.match_date)}</td><td>${h(e.opponent)}</td><td>${e.minute}'</td><td>${h(e.event_type)}</td>
        <td>${h(e.outcome || "")}</td><td class="num">${e.xg ? num(e.xg) : ""}</td></tr>`).join("")}</table></div></div>`;
  } catch (e) { el.innerHTML = errBox(e); }
}

function statBars(home, away) {
  if (!home || !away) return `<div class="muted">No stats yet.</div>`;
  const keys = Object.keys({ ...home, ...away }).filter((k) => k !== "team" && typeof (home[k] ?? away[k]) === "number");
  return `<div class="statbars">${keys.map((k) => {
    const a = Number(home[k] || 0), b = Number(away[k] || 0), t = a + b || 1;
    const fmt = (v) => (Number.isInteger(v) ? v : num(v));
    return `<div class="statbar"><div class="lbl"><b>${fmt(a)}</b><span>${h(k.replace(/_/g, " "))}</span><b>${fmt(b)}</b></div>
      <div class="bar"><i class="h" style="width:${(a / t) * 100}%"></i><i class="a" style="width:${(b / t) * 100}%"></i></div></div>`;
  }).join("")}</div>`;
}

/* -- live center (Cassandra) -- */
function tabLive() {
  const m = state.current;
  $("#matchBody").innerHTML = `
    <div class="card">
      <div class="card-head"><h2>Replay control</h2>${dbBadge("cassandra")}
        <span class="muted small">Replays the real StatsBomb events into Cassandra minute by minute</span></div>
      <div class="row wrap">
        <select id="rpSpeed"><option value="60">x60</option><option value="10">x10</option><option value="1">x1</option></select>
        <button data-a="start" class="primary">▶ Start</button><button data-a="pause">❚❚ Pause</button>
        <button data-a="resume">▶ Resume</button><button data-a="speed">Set speed</button>
        <button data-a="stop" class="danger">■ Stop &amp; finalize</button>
        <span id="rpInfo" class="muted small"></span>
      </div>
    </div>
    <div class="grid cols-2">
      <div class="card"><div class="card-head"><h2>Key events</h2>${dbBadge("cassandra")}</div>
        <div id="keyEvents" class="events">${spinner()}</div>
        <details class="query"><summary>CQL · events_by_match_type</summary><pre>SELECT period, event_index, minute, team_id, player_name, outcome, xg
FROM events_by_match_type
WHERE match_id = ? AND event_type = 'Shot';   -- partition (match_id, event_type)</pre></details></div>
      <div class="card"><div class="card-head"><h2>Team stats (counter table)</h2>${dbBadge("cassandra")}</div>
        <div id="liveStats">${spinner()}</div>
        <details class="query"><summary>CQL · team_stats_by_match</summary><pre>UPDATE team_stats_by_match SET value = value + 1
WHERE match_id = ? AND team_id = ? AND stat_name = ?;   -- counter column
SELECT team_id, stat_name, value FROM team_stats_by_match WHERE match_id = ?;</pre></details></div>
    </div>
    <div class="grid cols-2">
      <div class="card"><div class="card-head"><h2>Shot map</h2>${dbBadge("cassandra")}</div>
        <div id="shotMap">${spinner()}</div></div>
      <div class="card"><div class="card-head"><h2>Odds movement</h2>${dbBadge("cassandra")}
        <select id="oddsMarket"><option>1X2</option><option>OU_2_5</option><option>BTTS</option></select></div>
        <div id="oddsChart">${spinner()}</div>
        <details class="query"><summary>CQL · odds_by_match_market</summary><pre>SELECT match_minute, selection, odds, implied_prob FROM odds_by_match_market
WHERE match_id = ? AND market = ?;   -- clustered by match_minute ASC</pre></details></div>
    </div>
    <div class="card"><div class="card-head"><h2>Full event timeline (paged by clustering key)</h2>${dbBadge("cassandra")}</div>
      <div id="timeline"></div>
      <div class="row"><button id="tlMore">Load next 50</button><span id="tlCursor" class="muted small"></span></div>
      <details class="query"><summary>CQL · events_by_match</summary><pre>SELECT period, event_index, minute, second, event_type, team_name, player_name, outcome, xg
FROM events_by_match
WHERE match_id = ? AND (period, event_index) > (?, ?) LIMIT 50;   -- cursor paging, no OFFSET</pre></details></div>`;

  $$("#matchBody [data-a]").forEach((b) => (b.onclick = () => replayAction(b.dataset.a)));
  $("#oddsMarket").onchange = loadOdds;
  state.tl = { after_period: 0, after_index: -1, rows: [] };
  $("#timeline").innerHTML = "";
  $("#tlMore").onclick = loadTimelinePage;
  loadTimelinePage();
  refreshLive(true);
  if (["live", "paused"].includes(m.status)) startPolling();
}

async function replayAction(action) {
  const m = state.current;
  const speed = +$("#rpSpeed").value;
  try {
    const r = await POST(`/admin/matches/${m._id}/replay/${action}`, { speed });
    toast(`Replay ${action}: ${JSON.stringify(r).slice(0, 160)}`, "ok");
    if (action === "start" || action === "resume") { m.status = "live"; startPolling(); }
    setTimeout(() => refreshLive(true), 800);
  } catch (e) { toast(e.message, "err"); }
}

let seenEvents = new Set();
async function refreshLive(full) {
  const m = state.current;
  if (!m || state.matchTab !== "live") return;
  const homeId = m.home_team.team_id;
  // live state
  try {
    const s = await GET(`/matches/${m._id}/live`);
    $("#heroScore").textContent = `${s.home_score ?? 0}:${s.away_score ?? 0}`;
    $("#heroClock").innerHTML = `<span class="status ${h(s.status)}">${h(s.status)}</span>
      ${s.minute != null ? ` ${s.minute}'${String(s.second ?? 0).padStart(2, "0")}` : ""} · period ${s.period ?? "–"}
      ${s.replay_speed ? ` · x${s.replay_speed}` : ""}`;
    $("#rpInfo").textContent = `match_state: last_event_index ${s.last_event_index ?? "–"}, updated ${fmtDate(s.updated_at)}`;
    if (s.status === "finished" && state.poll) {
      stopPolling(); m.status = "finished"; toast("Match finished — the finalizer settled slips and wrote the report to ChromaDB", "ok");
      loadMatchList();
    }
  } catch (e) { $("#rpInfo").textContent = e.message; }
  // key events
  try {
    const [goals, cards, subs] = await Promise.all(["goals", "cards", "substitutions"].map((t) => GET(`/matches/${m._id}/events?type=${t}`)));
    const tag = (arr, icon, label) => arr.map((e) => ({ ...e, icon, label }));
    const all = [...tag(goals, "⚽", "Goal"), ...tag(cards, "🟨", null), ...tag(subs, "⇄", "Substitution")]
      .sort((a, b) => a.period - b.period || a.event_index - b.event_index);
    $("#keyEvents").innerHTML = all.length ? all.map((e) => {
      const key = `${e.period}-${e.event_index}`;
      const fresh = !full && !seenEvents.has(key);
      seenEvents.add(key);
      const icon = e.outcome === "Red Card" || e.outcome === "Second Yellow" ? "🟥" : e.icon;
      return `<div class="event ${e.team_id === homeId ? "home" : "away"} ${fresh ? "new" : ""}">
        <span class="min">${e.minute}'</span><span>${icon}</span>
        <span><b>${h(e.player_name || "")}</b> <span class="muted">${h(e.label || e.outcome || "")}${e.xg ? ` · xG ${num(e.xg)}` : ""}</span></span></div>`;
    }).join("") : `<div class="muted">No key events yet.</div>`;
    if (full) all.forEach((e) => seenEvents.add(`${e.period}-${e.event_index}`));
  } catch (e) { $("#keyEvents").innerHTML = errBox(e); }
  // stats
  try {
    const st = await GET(`/matches/${m._id}/stats`);
    $("#liveStats").innerHTML = statBars(st.home, st.away);
  } catch (e) { $("#liveStats").innerHTML = errBox(e); }
  // shots
  try { $("#shotMap").innerHTML = shotMapSVG(await GET(`/matches/${m._id}/shots`), homeId); }
  catch (e) { $("#shotMap").innerHTML = errBox(e); }
  loadOdds();
}

function shotMapSVG(shots, homeId) {
  const W = 120, H = 80;
  const line = 'fill="none" stroke="#ffffff30" stroke-width=".4"';
  let s = `<svg viewBox="-2 -2 ${W + 4} ${H + 4}" style="width:100%;background:#0f2a1a;border-radius:8px">
    <rect x="0" y="0" width="${W}" height="${H}" ${line}/><line x1="60" y1="0" x2="60" y2="80" ${line}/>
    <circle cx="60" cy="40" r="10" ${line}/>
    <rect x="0" y="18" width="18" height="44" ${line}/><rect x="102" y="18" width="18" height="44" ${line}/>
    <rect x="0" y="30" width="6" height="20" ${line}/><rect x="114" y="30" width="6" height="20" ${line}/>`;
  for (const sh of shots) {
    if (sh.location_x == null) continue;
    const home = sh.team_id === homeId;
    // StatsBomb coordinates always attack left→right: mirror the away team so it attacks the left goal.
    const x = home ? sh.location_x : W - sh.location_x, y = home ? sh.location_y : H - sh.location_y;
    const r = 1 + Math.sqrt(sh.xg || 0.02) * 4;
    const goal = sh.outcome === "Goal";
    const c = home ? "var(--home)" : "var(--away)";
    s += `<circle cx="${x}" cy="${y}" r="${r}" fill="${goal ? c : "none"}" stroke="${c}" stroke-width=".6" opacity="${goal ? 1 : .75}">
      <title>${h(sh.player_name)} · ${sh.minute}' · ${h(sh.outcome)} · xG ${num(sh.xg)}</title></circle>`;
  }
  const xg = (t) => shots.filter((x) => (x.team_id === homeId) === t).reduce((a, b) => a + (b.xg || 0), 0);
  return s + `</svg><div class="legend"><span><i style="background:var(--home)"></i>${h(state.current.home_team.name)} · ${shots.filter((x) => x.team_id === homeId).length} shots · xG ${num(xg(true))}</span>
    <span><i style="background:var(--away)"></i>${h(state.current.away_team.name)} · ${shots.filter((x) => x.team_id !== homeId).length} shots · xG ${num(xg(false))}</span>
    <span>filled = goal · size = xG</span></div>`;
}

async function loadOdds() {
  const el = $("#oddsChart");
  if (!el) return;
  const market = $("#oddsMarket").value;
  try {
    const rows = await GET(`/matches/${state.current._id}/odds/${market}/history`);
    el.innerHTML = lineChart(rows, market);
  } catch (e) { el.innerHTML = errBox(e); }
}

function lineChart(rows, market) {
  if (!rows.length) return `<div class="muted">No odds history yet. It is written while the match is replayed.</div>`;
  const W = 520, H = 220, P = { l: 36, r: 70, t: 10, b: 24 };
  const series = {};
  rows.forEach((r) => (series[r.selection] ||= []).push([r.match_minute, Number(r.odds)]));
  const xs = rows.map((r) => r.match_minute), ys = rows.map((r) => Number(r.odds));
  const x0 = Math.min(...xs), x1 = Math.max(...xs, x0 + 1);
  const y0 = Math.max(1, Math.min(...ys) * 0.95), y1 = Math.max(...ys) * 1.05;
  const X = (v) => P.l + ((v - x0) / (x1 - x0)) * (W - P.l - P.r);
  const Y = (v) => P.t + (1 - (v - y0) / (y1 - y0)) * (H - P.t - P.b);
  const colors = ["#4ea1ff", "#e8b931", "#f778ba"];
  let s = `<svg viewBox="0 0 ${W} ${H}" style="width:100%">`;
  for (let i = 0; i <= 4; i++) {
    const v = y0 + ((y1 - y0) * i) / 4;
    s += `<line x1="${P.l}" x2="${W - P.r}" y1="${Y(v)}" y2="${Y(v)}" stroke="#ffffff10"/><text x="${P.l - 4}" y="${Y(v) + 3}" text-anchor="end">${v.toFixed(2)}</text>`;
  }
  s += `<text x="${P.l}" y="${H - 6}">${x0}'</text><text x="${W - P.r}" y="${H - 6}" text-anchor="end">${x1}'</text>`;
  Object.entries(series).forEach(([sel, pts], i) => {
    pts.sort((a, b) => a[0] - b[0]);
    const c = colors[i % colors.length];
    s += `<polyline fill="none" stroke="${c}" stroke-width="2" points="${pts.map(([x, y]) => `${X(x)},${Y(y)}`).join(" ")}"/>`;
    const [lx, ly] = pts[pts.length - 1];
    s += `<circle cx="${X(lx)}" cy="${Y(ly)}" r="3" fill="${c}"/><text x="${X(lx) + 6}" y="${Y(ly) + 4}" style="fill:${c}">${h(sel)} ${ly.toFixed(2)}</text>`;
  });
  return s + `</svg><div class="muted small">${rows.length} rows in partition (${h(state.current._id)}, ${h(market)})</div>`;
}

async function loadTimelinePage() {
  const m = state.current, tl = state.tl;
  if (!tl) return;
  $("#tlMore").disabled = true;
  try {
    const r = await GET(`/matches/${m._id}/events?after_period=${tl.after_period}&after_index=${tl.after_index}&limit=50`);
    tl.rows.push(...r.events);
    $("#timeline").innerHTML = `<div class="scroll"><table><tr><th>#</th><th>Period</th><th>Min</th><th>Type</th><th>Team</th><th>Player</th><th>Outcome</th><th class="num">xG</th></tr>
      ${tl.rows.map((e) => `<tr><td class="muted">${e.event_index}</td><td>${e.period}</td><td>${e.minute}'${String(e.second ?? 0).padStart(2, "0")}</td>
        <td>${h(e.event_type)}</td><td>${h(e.team_name || "")}</td><td>${h(e.player_name || "")}</td><td>${h(e.outcome || "")}</td>
        <td class="num">${e.xg ? num(e.xg) : ""}</td></tr>`).join("")}</table></div>`;
    if (r.next) { tl.after_period = r.next.after_period; tl.after_index = r.next.after_index; $("#tlMore").disabled = false; }
    $("#tlCursor").textContent = r.next ? `cursor → (period ${r.next.after_period}, event_index ${r.next.after_index}) · ${tl.rows.length} rows loaded`
      : `${tl.rows.length} rows · end of partition`;
  } catch (e) { $("#timeline").innerHTML = errBox(e); }
}

function startPolling() {
  stopPolling();
  state.poll = setInterval(() => refreshLive(false), 2000);
}
function stopPolling() { if (state.poll) clearInterval(state.poll); state.poll = null; }

/* -- predictions on a match (Cassandra feed + Dgraph network picks + Mongo exposure) -- */
async function tabCommunity() {
  const m = state.current;
  $("#matchBody").innerHTML = `
    <div class="grid cols-2">
      <div class="card"><div class="card-head"><h2>Latest predictions on this match</h2>${dbBadge("cassandra")}</div>
        <div id="predFeed">${spinner()}</div>
        <details class="query"><summary>CQL · predictions_by_match</summary><pre>SELECT placed_at, slip_id, username, market, selection, odds, stake
FROM predictions_by_match
WHERE match_id = ? AND hour_bucket = ? LIMIT 20;   -- bucketed by hour, current + previous bucket</pre></details></div>
      <div class="card"><div class="card-head"><h2>What my network picked</h2>${dbBadge("dgraph")}
        <select id="npMarket"><option>1X2</option><option>OU_2_5</option><option>BTTS</option></select></div>
        <div id="netPicks">${state.user ? spinner() : `<div class="muted">Log in on "My predictions" to see what the people you follow picked.</div>`}</div>
        <details class="query"><summary>DQL · 2-hop + @groupby</summary><pre>var(func: eq(user_id, $a)) { N1 as follows { N2 as follows } }
var(func: eq(match_id, $m)) { ON_MATCH as ~on_match @filter(eq(market, $k)) }
var(func: uid(N1, N2)) { made { has_pick @filter(uid(ON_MATCH)) { NP as uid } } }
by_selection(func: uid(NP)) @groupby(selection) { count(uid) }</pre></details></div>
    </div>
    <div class="card"><div class="card-head"><h2>Exposure by selection (pending slips)</h2>${dbBadge("mongo")}</div><div id="matchExposure">${spinner()}</div></div>`;
  GET(`/matches/${m._id}/predictions/feed?limit=30`).then((rows) => {
    $("#predFeed").innerHTML = rows.length ? `<div class="scroll"><table><tr><th>When</th><th>User</th><th>Pick</th><th class="num">Odds</th><th class="num">Stake</th></tr>
      ${rows.map((r) => `<tr><td>${fmtDate(r.placed_at)}</td><td>@${h(r.username)}</td><td>${h(r.market)} · <b>${h(r.selection)}</b></td>
        <td class="num">${num(r.odds)}</td><td class="num">${money(r.stake)}</td></tr>`).join("")}</table></div>`
      : `<div class="muted">No predictions in the last two hour buckets. Place one from the "Match document" tab and it appears here.</div>`;
  }).catch((e) => ($("#predFeed").innerHTML = errBox(e)));
  const loadNP = () => {
    if (!state.user) return;
    GET(`/users/${state.user._id}/network/picks?match_id=${m._id}&market=${$("#npMarket").value}`).then((r) => {
      const total = Object.values(r.counts).reduce((a, b) => a + b, 0);
      $("#netPicks").innerHTML = total ? `<div class="bars">${Object.entries(r.counts).sort((a, b) => b[1] - a[1]).map(([sel, c]) => `
        <div class="hbar"><span>${h(sel)}</span><div class="track"><i style="width:${(c / total) * 100}%;background:var(--dgraph)"></i></div><span>${c} (${pct(c / total)})</span></div>`).join("")}</div>
        <div class="muted small">Pickers: ${r.pickers.slice(0, 12).map((p) => (p.slip || []).map((s) => `@${h(s.author?.[0]?.username || "?")} → ${h(p.selection)}`).join(", ")).join(", ")}</div>`
        : `<div class="muted">Nobody within 2 hops of @${h(state.user.username)} picked this market.</div>`;
    }).catch((e) => ($("#netPicks").innerHTML = errBox(e)));
  };
  $("#npMarket").onchange = loadNP;
  loadNP();
  GET(`/admin/matches/${m._id}/exposure`).then((rows) => ($("#matchExposure").innerHTML = exposureTable(rows)))
    .catch((e) => ($("#matchExposure").innerHTML = errBox(e)));
}

function exposureTable(rows) {
  if (!rows.length) return `<div class="muted">No pending slips on this match.</div>`;
  const max = Math.max(...rows.map((r) => r.max_liability));
  return `<table><tr><th>Market</th><th>Selection</th><th class="num">Slips</th><th class="num">Total stake</th><th>Max liability</th></tr>
    ${rows.map((r) => `<tr><td>${h(r.market)}</td><td><b>${h(r.selection)}</b></td><td class="num">${r.slips}</td><td class="num">${money(r.total_stake)}</td>
      <td><div class="hbar" style="grid-template-columns:1fr 80px"><div class="track"><i style="width:${(r.max_liability / max) * 100}%;background:var(--bad)"></i></div><span>${money(r.max_liability)}</span></div></td></tr>`).join("")}</table>`;
}

/* -- similar matches (ChromaDB) -- */
async function tabSimilar() {
  const m = state.current;
  $("#matchBody").innerHTML = `<div class="card"><div class="card-head"><h2>Matches with the most similar report</h2>${dbBadge("chroma")}</div>
    <div id="similar">${spinner()}</div>
    <details class="query"><summary>Chroma call</summary><pre>emb = match_reports.get(ids=["${h(m._id)}:summary:0"], include=["embeddings"])
match_reports.query(query_embeddings=emb, n_results=5,
  where={"$and":[{"chunk_type":"summary"},{"match_id":{"$ne":"${h(m._id)}"}}]})</pre></details></div>`;
  try {
    const rows = await GET(`/matches/${m._id}/similar`);
    $("#similar").innerHTML = rows.map((r) => `<div class="hit">
      <div class="row"><b style="flex:1"><a href="#" data-id="${h(r.match_id)}" style="color:var(--text)">${h(r.match)}</a></b>
        <span class="muted small">cosine distance ${num(r.distance, 4)}</span></div>
      <div class="dist"><i style="width:${Math.min(100, r.distance * 100)}%"></i></div>
      <div class="muted">${h(r.summary)}</div></div>`).join("");
    $$("#similar [data-id]").forEach((a) => (a.onclick = (ev) => { ev.preventDefault(); openMatch(a.dataset.id, "similar"); }));
  } catch (e) { $("#similar").innerHTML = errBox(e); }
}

/* ---------- BET SLIP ---------- */
const inSlip = (mid, k, s) => state.slip.some((l) => l.match_id === mid && l.market === k && l.selection === s);
function toggleLeg(m, k, s, odds) {
  if (inSlip(m._id, k, s)) state.slip = state.slip.filter((l) => !(l.match_id === m._id && l.market === k && l.selection === s));
  else {
    state.slip = state.slip.filter((l) => l.match_id !== m._id); // one leg per match
    if (state.slip.length >= 5) { toast("A slip has at most 5 selections", "err"); return; }
    state.slip.push({ match_id: m._id, market: k, selection: s, odds, label: `${m.home_team.name} – ${m.away_team.name}` });
  }
  renderSlip();
  if (state.matchTab === "overview") tabOverview();
}
function renderSlip() {
  $("#slip").classList.toggle("hidden", !state.slip.length);
  $("#slipLegs").innerHTML = state.slip.map((l, i) => `<div class="leg"><span>${h(l.label)}<br><b>${h(l.market)} · ${h(l.selection)}</b></span>
    <span>${num(l.odds)} <button class="ghost" data-i="${i}">×</button></span></div>`).join("");
  $$("#slipLegs [data-i]").forEach((b) => (b.onclick = () => { state.slip.splice(+b.dataset.i, 1); renderSlip(); if (state.current) renderMatchTab(); }));
  const total = state.slip.reduce((a, l) => a * l.odds, 1);
  $("#slipOdds").textContent = `${state.slip.length > 1 ? "Parlay" : "Single"} · total odds ${num(total)} · returns ${money(total * (+$("#slipStake").value || 0))}`;
}
$("#slipStake").oninput = renderSlip;
$("#slipClear").onclick = () => { state.slip = []; renderSlip(); if (state.current) renderMatchTab(); };
$("#slipPlace").onclick = async () => {
  if (!state.user) { toast("Log in first (My predictions tab)", "err"); show("me"); return; }
  try {
    const slip = await POST("/betslips", {
      user_id: state.user._id, stake: +$("#slipStake").value, device: "web",
      selections: state.slip.map(({ match_id, market, selection }) => ({ match_id, market, selection })),
    });
    toast(`Slip ${slip._id} placed: ${slip.type}, odds ${num(slip.total_odds)}, potential ${money(slip.potential_return)}`, "ok");
    state.slip = []; renderSlip();
    if (state.current) renderMatchTab();
  } catch (e) { toast(e.message, "err"); }
};

/* ---------- MY PREDICTIONS ---------- */
loaders.me = () => (state.user ? renderMe() : renderLogin());

function renderLogin() {
  $("#meContent").innerHTML = `<div class="grid cols-2">
    <div class="card"><div class="card-head"><h2>Log in</h2>${dbBadge("mongo")}</div>
      <form id="loginForm" class="row"><input id="loginUser" placeholder="username, e.g. alex_lnd" style="flex:1"><button class="primary">Log in</button></form>
      <div class="muted small">Demo users from the seed: <a href="#" class="quick" data-u="alex_lnd">alex_lnd</a>, <a href="#" class="quick" data-u="santi_fh">santi_fh</a></div>
      <div class="muted small">Login reads <code>users</code> by the unique index on <code>username</code> and logs a LOGIN row in Cassandra <code>user_activity_by_day</code>.</div></div>
    <div class="card"><div class="card-head"><h2>Register</h2>${dbBadge("mongo")}${dbBadge("dgraph")}${dbBadge("cassandra")}</div>
      <form id="regForm" class="stack">
        <div class="row"><input id="regUser" placeholder="username" style="flex:1"><input id="regEmail" placeholder="email" style="flex:1"></div>
        <div class="row"><input id="regName" placeholder="display name" style="flex:1"><input id="regCountry" placeholder="MX" size="4"><button>Create</button></div>
      </form>
      <div class="muted small">Validated by <code>$jsonSchema</code>, unique username/email, then upserted as a <code>User</code> node in Dgraph with the same id.</div></div></div>`;
  $("#loginForm").onsubmit = (e) => { e.preventDefault(); login($("#loginUser").value); };
  $$(".quick").forEach((a) => (a.onclick = (e) => { e.preventDefault(); login(a.dataset.u); }));
  $("#regForm").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const u = await POST("/users", { username: $("#regUser").value, email: $("#regEmail").value,
        display_name: $("#regName").value, country: $("#regCountry").value, device: "web" });
      toast(`User ${u._id} created with a 1000.00 balance`, "ok");
      setUser(u); renderMe();
    } catch (err) { toast(err.message, "err"); }
  };
}

async function login(username) {
  try { const u = await POST("/sessions", { username, device: "web" }); setUser(u); toast(`Welcome @${u.username}`, "ok"); renderMe(); }
  catch (e) { toast(e.message, "err"); }
}

async function renderMe() {
  const uid = state.user._id;
  $("#meContent").innerHTML = `
    <div class="card" id="profileCard">${spinner()}</div>
    <div class="grid cols-2">
      <div class="card"><div class="card-head"><h2>Dashboard</h2>${dbBadge("mongo")}</div><div id="dash">${spinner()}</div>
        <details class="query"><summary>Aggregation with $facet</summary><pre>db.betslips.aggregate([
  {$match: {user_id, status: {$in: ["won","lost"]}}},
  {$facet: {
    overall:   [{$group: {slips, won, staked, returned}}, {$project: {win_rate, profit, roi}}],
    by_market: [{$unwind: "$selections"}, {$group: {_id: "$selections.market", picks, hits}}, ...]
  }}])</pre></details></div>
      <div class="card"><div class="card-head"><h2>Today's activity</h2>${dbBadge("cassandra")}</div><div id="activity">${spinner()}</div>
        <details class="query"><summary>CQL · user_activity_by_day</summary><pre>SELECT activity_ts, activity_type, entity_type, entity_id, device, details
FROM user_activity_by_day WHERE user_id = ? AND activity_date = ?;   -- one partition per user per day</pre></details></div>
    </div>
    <div class="card"><div class="card-head"><h2>Slip history</h2>${dbBadge("mongo")}
      <div class="filters" id="slipFilter"><button class="chip active" data-s="">All</button><button class="chip" data-s="pending">Pending</button>
        <button class="chip" data-s="won">Won</button><button class="chip" data-s="lost">Lost</button></div></div>
      <div id="history">${spinner()}</div>
      <div class="row"><button id="hPrev">← Prev</button><span id="hPage" class="muted small"></span><button id="hNext">Next →</button></div>
      <details class="query"><summary>MQL · index i5_user_status_placed</summary><pre>db.betslips.find({user_id, status}).sort({placed_at: -1}).skip((page-1)*20).limit(20)</pre></details></div>`;

  GET(`/users/${uid}`).then((u) => {
    const st = u.stats || {};
    $("#profileCard").innerHTML = `<div class="card-head"><h2>${h(u.display_name)} <span class="muted">@${h(u.username)} · ${h(u.country || "")}</span></h2>${dbBadge("mongo")}
      <span class="muted small">id <code>${h(u._id)}</code> · member since ${fmtDay(u.created_at)}</span></div>
      <div class="kpis">
        <div class="kpi"><b>${money(u.balance)}</b><span>balance</span></div>
        <div class="kpi"><b>${st.slips_placed ?? 0}</b><span>slips placed</span></div>
        <div class="kpi"><b class="pos">${st.slips_won ?? 0}</b><span>won</span></div>
        <div class="kpi"><b class="neg">${st.slips_lost ?? 0}</b><span>lost</span></div>
        <div class="kpi"><b>${st.followers_count ?? 0}</b><span>followers</span></div>
        <div class="kpi"><b>${st.following_count ?? 0}</b><span>following</span></div>
        <div class="kpi"><b>${(u.active_slips || []).length}</b><span>active slips (embedded, last 20)</span></div>
      </div>
      <div class="muted small">Favourite teams: ${(u.preferences?.favorite_teams || []).map((t) => h(t.name)).join(", ") || "none"} ·
        odds format ${h(u.preferences?.odds_format)} · language ${h(u.preferences?.language)}</div>`;
  }).catch((e) => ($("#profileCard").innerHTML = errBox(e)));

  GET(`/users/${uid}/dashboard`).then((d) => {
    const o = d.overall || {};
    $("#dash").innerHTML = `<div class="kpis">
        <div class="kpi"><b>${o.slips ?? 0}</b><span>settled slips</span></div>
        <div class="kpi"><b>${pct(o.win_rate)}</b><span>win rate</span></div>
        <div class="kpi"><b class="${o.profit >= 0 ? "pos" : "neg"}">${money(o.profit)}</b><span>profit</span></div>
        <div class="kpi"><b class="${o.roi >= 0 ? "pos" : "neg"}">${pct(o.roi)}</b><span>ROI</span></div>
        <div class="kpi"><b>${d.pending}</b><span>pending</span></div></div>
      <h3>Hit rate by market</h3>
      <div class="bars">${(d.by_market || []).map((b) => `<div class="hbar"><span>${h(b.market)}</span>
        <div class="track"><i style="width:${b.hit_rate * 100}%;background:var(--mongo)"></i></div><span>${b.hits}/${b.picks} · ${pct(b.hit_rate)}</span></div>`).join("") || `<span class="muted">No settled picks.</span>`}</div>`;
  }).catch((e) => ($("#dash").innerHTML = errBox(e)));

  GET(`/users/${uid}/activity?date=${todayISO()}`).then((rows) => {
    $("#activity").innerHTML = rows.length ? `<div class="scroll"><table><tr><th>Time</th><th>Activity</th><th>Entity</th><th>Device</th></tr>
      ${rows.map((r) => `<tr><td>${new Date(r.activity_ts).toLocaleTimeString()}</td><td><b>${h(r.activity_type)}</b></td>
        <td>${h(r.entity_type)} <code>${h(r.entity_id)}</code></td><td>${h(r.device)}</td></tr>`).join("")}</table></div>` : `<div class="muted">No activity today.</div>`;
  }).catch((e) => ($("#activity").innerHTML = errBox(e)));

  let status = "", page = 1;
  const loadHistory = async () => {
    $("#history").innerHTML = spinner();
    try {
      const r = await GET(`/users/${uid}/slips?page=${page}${status ? "&status=" + status : ""}`);
      $("#hPage").textContent = `page ${r.page} · ${r.slips.length} slips`;
      $("#hPrev").disabled = page <= 1; $("#hNext").disabled = r.slips.length < r.page_size;
      $("#history").innerHTML = r.slips.length ? `<table><tr><th>Placed</th><th>Slip</th><th>Selections</th><th class="num">Stake</th><th class="num">Odds</th><th class="num">Payout</th><th>Status</th><th></th></tr>
        ${r.slips.map((s) => `<tr><td>${fmtDate(s.placed_at)}</td><td><code>${h(s._id)}</code><br><span class="muted small">${h(s.type)}</span></td>
          <td class="small">${s.selections.map((l) => `${h(l.home_team)} – ${h(l.away_team)}: <b>${h(l.market)} ${h(l.selection)}</b> @${num(l.odds)} <span class="outcome ${h(l.result)}">${h(l.result)}</span>`).join("<br>")}</td>
          <td class="num">${money(s.stake)}</td><td class="num">${num(s.total_odds)}</td><td class="num">${money(s.payout)}</td>
          <td><span class="outcome ${h(s.status)}">${h(s.status)}</span></td>
          <td><button class="ghost small" data-social="${h(s._id)}">Social</button></td></tr>`).join("")}</table><div id="slipSocial"></div>` : `<div class="muted">No slips.</div>`;
      $$("#history [data-social]").forEach((b) => (b.onclick = () => showSlipSocial(b.dataset.social, $("#slipSocial"))));
    } catch (e) { $("#history").innerHTML = errBox(e); }
  };
  $$("#slipFilter .chip").forEach((c) => (c.onclick = () => {
    $$("#slipFilter .chip").forEach((x) => x.classList.remove("active")); c.classList.add("active");
    status = c.dataset.s; page = 1; loadHistory();
  }));
  $("#hPrev").onclick = () => { page--; loadHistory(); };
  $("#hNext").onclick = () => { page++; loadHistory(); };
  loadHistory();
}

async function showSlipSocial(slipId, el) {
  el.innerHTML = spinner();
  try {
    const d = await GET(`/predictions/${slipId}/social`);
    el.innerHTML = `<div class="card" style="background:var(--panel-2)"><div class="card-head"><h3>Slip <code>${h(slipId)}</code> · ❤ ${d.like_count} likes</h3>${dbBadge("dgraph")}</div>
      ${(d.comments || []).map((c) => `<div class="small"><b>@${h(c.author?.username)}</b> ${h(c.text)} <span class="muted">${fmtDate(c.created_at)}</span></div>`).join("") || `<div class="muted small">No comments.</div>`}
      ${state.user ? `<form class="row" id="cmtForm"><input id="cmtText" placeholder="Write a comment" style="flex:1" maxlength="280"><button>Comment</button><button type="button" id="likeBtn">❤ Like</button></form>` : ""}</div>`;
    if (state.user) {
      $("#cmtForm").onsubmit = async (e) => { e.preventDefault();
        try { await POST(`/predictions/${slipId}/comments`, { user_id: state.user._id, text: $("#cmtText").value }); showSlipSocial(slipId, el); }
        catch (err) { toast(err.message, "err"); } };
      $("#likeBtn").onclick = async () => {
        try { await POST(`/predictions/${slipId}/likes`, { user_id: state.user._id }); showSlipSocial(slipId, el); }
        catch (err) { toast(err.message, "err"); } };
    }
  } catch (e) { el.innerHTML = errBox(e); }
}

/* ---------- SOCIAL GRAPH (Dgraph) ---------- */
loaders.social = () => {
  if (!state.user) {
    $("#socialContent").innerHTML = `<div class="empty">Log in on "My predictions" to explore the social graph.</div>`;
    return;
  }
  renderSocial(state.socialUser || state.user);
};

async function renderSocial(focus) {
  state.socialUser = focus;
  const me = state.user;
  const isMe = focus._id === me._id;
  $("#socialContent").innerHTML = `
    <div class="grid cols-2" style="grid-template-columns: 3fr 2fr">
      <div class="card"><div class="card-head"><h2>Network of @${h(focus.username)}</h2>${dbBadge("dgraph")}
        ${isMe ? "" : `<button id="backMe" class="ghost">← back to me</button>`}</div>
        <div id="graph" class="graph-wrap">${spinner()}</div>
        <div class="legend"><span><i style="background:var(--dgraph)"></i>focus</span><span><i style="background:var(--home)"></i>follows (out)</span>
          <span><i style="background:var(--away)"></i>follower (in, via ~follows)</span><span><i style="background:var(--good)"></i>mutual</span>
          <span>click a node to walk the graph</span></div>
        <details class="query"><summary>DQL · @reverse edge + count</summary><pre>me(func: eq(user_id, $a)) {
  username  following_count: count(follows)  followers_count: count(~follows)
  following: follows (first: 50) { user_id username }
  followers: ~follows (first: 50) { user_id username }
}</pre></details></div>
      <div class="stack">
        <div class="card"><div class="card-head"><h2>Shortest path</h2>${dbBadge("dgraph")}</div>
          <form id="pathForm" class="row"><span class="muted">@${h(me.username)} →</span><input id="pathTarget" placeholder="username" style="flex:1"><button>Find</button></form>
          <div id="pathResult"></div>
          <details class="query"><summary>DQL · shortest</summary><pre>path as shortest(from: uid(A), to: uid(B), depth: 6) { follows }</pre></details></div>
        <div class="card"><div class="card-head"><h2>Who to follow</h2>${dbBadge("dgraph")}</div><div id="suggest">${spinner()}</div>
          <details class="query"><summary>DQL · friends-of-friends scored with math()</summary><pre>var(func: uid(FOF)) @filter(NOT uid(F) AND NOT uid(ME) AND eq(is_active, true)) {
  shared as count(favorite_team @filter(uid(MYTEAMS)))
  mutual as count(~follows @filter(uid(F)))
  score  as math(shared * 1000 + mutual) }</pre></details></div>
      </div>
    </div>
    <div class="grid cols-2">
      <div class="card"><div class="card-head"><h2>Feed from people I follow</h2>${dbBadge("dgraph")}${dbBadge("mongo")}</div><div id="feed" class="stack">${spinner()}</div></div>
      <div class="card"><div class="card-head"><h2>Leaderboard of my network</h2>${dbBadge("dgraph")}</div><div id="netBoard">${spinner()}</div>
        <details class="query"><summary>DQL · count + math + val</summary><pre>var(func: uid(F)) { w as count(made @filter(eq(outcome, "won"))) }
var(func: uid(F)) { s as count(made @filter(eq(outcome,"won") OR eq(outcome,"lost"))) }
var(func: uid(F)) { acc as math(w / max(s, 1.0)) }
board(func: uid(F), orderdesc: val(acc)) @filter(ge(val(s), 10)) { username accuracy: val(acc) }</pre></details></div>
    </div>`;
  if (!isMe) $("#backMe").onclick = () => renderSocial(me);
  $("#pathForm").onsubmit = (e) => { e.preventDefault(); findPath($("#pathTarget").value); };

  try {
    const net = await GET(`/users/${focus._id}/network`);
    $("#graph").innerHTML = graphSVG(focus, net);
    $$("#graph .node").forEach((n) => (n.onclick = () => n.dataset.id !== focus._id && renderSocial({ _id: n.dataset.id, username: n.dataset.u })));
    const myFollowing = isMe ? new Set(net.following.map((u) => u.user_id)) : null;
    loadSuggestions(myFollowing);
  } catch (e) { $("#graph").innerHTML = errBox(e); }

  GET(`/users/${me._id}/feed?limit=15`).then((items) => {
    $("#feed").innerHTML = items.length ? items.map((it) => `<div class="feed-item">
      <div class="row"><b style="flex:1">@${h(it.author?.[0]?.username || "?")}</b><span class="muted small">${fmtDate(it.placed_at)}</span>
        <span class="outcome ${h(it.outcome)}">${h(it.outcome)}</span></div>
      <div class="legs">${(it.selections || []).map((l) => `${h(l.home_team)} – ${h(l.away_team)}: <b>${h(l.market)} ${h(l.selection)}</b> @${num(l.odds)}`).join("<br>")}</div>
      <div class="row small"><span class="muted" style="flex:1">stake ${money(it.stake)} · odds ${num(it.total_odds)}</span>
        <button class="ghost" data-like="${h(it.slip_id)}">❤ ${it.likes}</button></div></div>`).join("") : `<div class="muted">The people you follow have no predictions yet.</div>`;
    $$("#feed [data-like]").forEach((b) => (b.onclick = async () => {
      try { const r = await POST(`/predictions/${b.dataset.like}/likes`, { user_id: me._id }); b.textContent = `❤ ${r.like_count}`; }
      catch (err) { toast(err.message, "err"); } }));
  }).catch((e) => ($("#feed").innerHTML = errBox(e)));

  GET(`/users/${me._id}/network/leaderboard`).then((rows) => {
    $("#netBoard").innerHTML = rows.length ? `<table><tr><th>#</th><th>User</th><th class="num">Won</th><th class="num">Settled</th><th>Accuracy</th></tr>
      ${rows.map((r, i) => `<tr><td>${i + 1}</td><td>@${h(r.username)}</td><td class="num">${r.won}</td><td class="num">${r.settled}</td>
        <td><div class="hbar" style="grid-template-columns:1fr 54px"><div class="track"><i style="width:${r.accuracy * 100}%;background:var(--dgraph)"></i></div><span>${pct(r.accuracy)}</span></div></td></tr>`).join("")}</table>`
      : `<div class="muted">Nobody you follow has 10 settled predictions yet.</div>`;
  }).catch((e) => ($("#netBoard").innerHTML = errBox(e)));
}

function graphSVG(focus, net) {
  const W = 640, H = 520, cx = W / 2, cy = H / 2;
  const nodes = new Map();
  net.following.forEach((u) => nodes.set(u.user_id, { ...u, out: true }));
  net.followers.forEach((u) => nodes.set(u.user_id, { ...(nodes.get(u.user_id) || u), in: true }));
  const list = [...nodes.values()].sort((a, b) => (b.out && b.in) - (a.out && a.in) || (b.out ? 1 : 0) - (a.out ? 1 : 0));
  const n = list.length || 1;
  const R = Math.min(215, 150 + n * 2);
  let edges = "", dots = "";
  list.forEach((u, i) => {
    const a = (i / n) * Math.PI * 2 - Math.PI / 2;
    const x = cx + Math.cos(a) * R, y = cy + Math.sin(a) * R;
    const color = u.out && u.in ? "var(--good)" : u.out ? "var(--home)" : "var(--away)";
    if (u.out) edges += `<line x1="${cx}" y1="${cy}" x2="${x}" y2="${y}" stroke="${color}" stroke-opacity=".45" marker-end="url(#gaOut)"/>`;
    if (u.in) edges += `<line x1="${x}" y1="${y}" x2="${cx}" y2="${cy}" stroke="${color}" stroke-opacity=".45" marker-end="url(#gaIn)" ${u.out ? 'stroke-dasharray="3 3"' : ""}/>`;
    const lx = cx + Math.cos(a) * (R + 16), anchor = Math.cos(a) > 0.2 ? "start" : Math.cos(a) < -0.2 ? "end" : "middle";
    dots += `<g class="node" data-id="${h(u.user_id)}" data-u="${h(u.username)}"><circle cx="${x}" cy="${y}" r="7" fill="${color}"/>
      ${n <= 60 ? `<text x="${lx}" y="${cy + Math.sin(a) * (R + 16) + 3}" text-anchor="${anchor}">${h(u.username)}</text>` : ""}<title>@${h(u.username)}</title></g>`;
  });
  return `<svg viewBox="0 0 ${W} ${H}">
    <defs><marker id="gaOut" viewBox="0 0 10 10" refX="17" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0L10,5L0,10z" fill="#4ea1ff"/></marker>
      <marker id="gaIn" viewBox="0 0 10 10" refX="26" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0L10,5L0,10z" fill="#f778ba"/></marker></defs>
    ${edges}${dots}
    <g class="node" data-id="${h(focus._id)}"><circle cx="${cx}" cy="${cy}" r="22" fill="var(--dgraph)"/>
      <text x="${cx}" y="${cy + 4}" text-anchor="middle" style="font-weight:700">@${h(net.username || focus.username)}</text></g>
    <text x="10" y="20">following: ${net.following_count} · followers: ${net.followers_count}</text>
  </svg>`;
}

async function loadSuggestions(myFollowing) {
  const me = state.user;
  try {
    const rows = await GET(`/users/${me._id}/suggestions`);
    $("#suggest").innerHTML = rows.length ? `<table><tr><th>User</th><th class="num">Shared teams</th><th class="num">Mutual follows</th><th></th></tr>
      ${rows.map((r) => `<tr><td>@${h(r.username)}</td><td class="num">${r.shared_teams}</td><td class="num">${r.mutual_follows}</td>
        <td><button class="small" data-f="${h(r.user_id)}">Follow</button></td></tr>`).join("")}</table>` : `<div class="muted">No suggestions.</div>`;
    $$("#suggest [data-f]").forEach((b) => (b.onclick = async () => {
      try { await POST(`/users/${me._id}/follow/${b.dataset.f}`); toast("Edge User -follows-> User written in Dgraph; counters updated in MongoDB", "ok"); renderSocial(me); }
      catch (e) { toast(e.message, "err"); } }));
  } catch (e) { $("#suggest").innerHTML = errBox(e); }
}

async function findPath(username) {
  const el = $("#pathResult");
  el.innerHTML = spinner();
  try {
    const target = await GET(`/users?username=${encodeURIComponent(username)}`);
    const r = await GET(`/users/${state.user._id}/path/${target._id}`);
    el.innerHTML = r.path.length ? `<div class="path-chain">${r.path.map((p) => `<span class="hop">@${h(p.username)}</span>`).join('<span class="arrow">→</span>')}</div>
      <div class="muted small">${r.hops} hop${r.hops === 1 ? "" : "s"} along <code>follows</code></div>` : `<div class="muted">No path within 6 hops.</div>`;
  } catch (e) { el.innerHTML = errBox(e); }
}

/* ---------- AI ---------- */
const EXAMPLES = ["Who scored for Bayer Leverkusen against Bayern Munich?", "How did Florian Wirtz play this season?",
  "Which match had the most shots?", "What is the capital of France?"];
loaders.ai = async () => {
  $("#askExamples").innerHTML = EXAMPLES.map((q) => `<button type="button" class="chip">${h(q)}</button>`).join("");
  $$("#askExamples .chip").forEach((c) => (c.onclick = () => { $("#askQ").value = c.textContent; $("#askForm").requestSubmit(); }));
  if ($("#askMatch").options.length <= 1) {
    try {
      const ms = state.matches.length ? state.matches : await GET("/matches");
      $("#askMatch").innerHTML = `<option value="">Any match</option>` + ms.filter((m) => m.status === "finished")
        .map((m) => `<option value="${h(m._id)}">${h(m.home_team.name)} – ${h(m.away_team.name)}</option>`).join("");
    } catch { /* the select stays with "Any match" */ }
  }
};
$("#askForm").onsubmit = async (e) => {
  e.preventDefault();
  const el = $("#askResult");
  el.innerHTML = spinner("Retrieving passages and asking llama3.2:3b… (the first answer can take a minute)");
  const body = { question: $("#askQ").value || $("#askQ").placeholder, device: "web" };
  if ($("#askMatch").value) body.match_id = $("#askMatch").value;
  if ($("#askTeam").value) body.team_id = $("#askTeam").value;
  if (state.user) body.user_id = state.user._id;
  try {
    const r = await POST("/ask", body);
    el.innerHTML = `<div class="answer ${r.used_llm ? "" : "none"}">${h(r.answer)}</div>
      <div class="muted small">${r.used_llm ? "Answer generated by the LLM from the passages below" : "No passage was close enough, so the LLM was not called"} ·
        closest distance ${num(r.closest_distance, 4)} · threshold ${num(r.max_distance, 2)}</div>
      ${r.sources.length ? `<div><h3>Sources</h3>${r.sources.map((s) => `<div class="source"><span class="n">${s.number}</span>
        <span>${h(s.label)} <span class="muted">· ${h(s.collection)} · <code>${h(s.id)}</code></span></span>
        <span class="row"><span class="dist" style="flex:1"><i style="width:${Math.min(100, s.distance * 100)}%"></i><b style="left:${r.max_distance * 100}%"></b></span>${num(s.distance, 3)}</span></div>`).join("")}</div>` : ""}`;
  } catch (err) { el.innerHTML = errBox(err); }
};
$("#semForm").onsubmit = async (e) => {
  e.preventDefault();
  const el = $("#semResult");
  el.innerHTML = spinner();
  const q = $("#semQ").value || $("#semQ").placeholder;
  try {
    const rows = await GET(`/search/semantic?q=${encodeURIComponent(q)}&n=8${$("#semTeam").value ? "&team_id=" + encodeURIComponent($("#semTeam").value) : ""}`);
    el.innerHTML = `<div class="stack">${rows.map((r) => `<div class="hit"><div class="meta">${dbBadge("chroma")}<span>${h(r.collection)}</span><code>${h(r.id)}</code>
      <span>distance ${num(r.distance, 4)}</span>${r.metadata.match_id ? `<a href="#" data-id="${h(r.metadata.match_id)}">open match</a>` : ""}</div>
      <div class="dist"><i style="width:${Math.min(100, r.distance * 100)}%"></i></div><div>${h(r.document)}</div></div>`).join("") || `<div class="muted">No results.</div>`}</div>`;
    $$("#semResult [data-id]").forEach((a) => (a.onclick = (ev) => { ev.preventDefault(); openMatch(a.dataset.id); }));
  } catch (err) { el.innerHTML = errBox(err); }
};

/* ---------- ADMIN ---------- */
loaders.admin = async () => {
  $("#apiBase").value = API;
  const lb = $("#leaderboard");
  lb.innerHTML = spinner();
  GET("/leaderboard").then((rows) => {
    lb.innerHTML = rows.length ? `<div class="scroll"><table><tr><th>#</th><th>User</th><th>Country</th><th class="num">Slips</th><th class="num">ROI</th></tr>
      ${rows.map((r, i) => `<tr><td>${i + 1}</td><td>@${h(r.username)}</td><td>${h(r.country || "")}</td><td class="num">${r.slips}</td>
        <td class="num" style="color:${r.roi >= 0 ? "var(--good)" : "var(--bad)"}">${pct(r.roi)}</td></tr>`).join("")}</table></div>` : `<div class="muted">No users with 10+ settled slips in 30 days.</div>`;
  }).catch((e) => (lb.innerHTML = errBox(e)));
  try {
    const ms = await GET("/matches?status=scheduled");
    $("#expMatch").innerHTML = ms.map((m) => `<option value="${h(m._id)}">${h(m.home_team.name)} – ${h(m.away_team.name)}</option>`).join("");
    if (ms.length) loadExposure();
  } catch (e) { $("#exposure").innerHTML = errBox(e); }
};
async function loadExposure() {
  const el = $("#exposure");
  el.innerHTML = spinner();
  try { el.innerHTML = exposureTable(await GET(`/admin/matches/${$("#expMatch").value}/exposure`)); }
  catch (e) { el.innerHTML = errBox(e); }
}
$("#expBtn").onclick = loadExposure;
$("#noteForm").onsubmit = async (e) => {
  e.preventDefault();
  try {
    const r = await POST("/admin/notes", { text: $("#noteText").value, team_id: $("#noteTeam").value, kind: $("#noteKind").value });
    $("#noteResult").innerHTML = `<div class="answer">Note <code>${h(r.note_id)}</code> embedded in ${r.chunks} chunk(s) into <code>analyst_notes</code>. Ask about it in the AI analyst tab.</div>`;
  } catch (err) { $("#noteResult").innerHTML = errBox(err); }
};
$("#apiForm").onsubmit = (e) => {
  e.preventDefault();
  API = $("#apiBase").value.replace(/\/$/, "");
  localStorage.setItem("ss_api", API);
  toast("API address saved: " + API, "ok");
};

/* ---------- start ---------- */
setUser(state.user);
const startView = location.hash.slice(1);
show(startView in loaders ? startView : "overview");
