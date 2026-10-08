const state = {signals: [], market: null, regime: null, events: [], anomalies: [], player: null};

const $ = (id) => document.getElementById(id);
const api = async (path) => {
  const response = await fetch(path, {headers: {"Accept": "application/json"}});
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try { const body = await response.json(); detail = body.detail || detail; } catch {}
    throw new Error(detail);
  }
  return response.json();
};

const money = (value) => value == null ? "—" : `${Number(value).toLocaleString("pl-PL")} coins`;
const pct = (value) => value == null ? "—" : `${value > 0 ? "+" : ""}${Number(value).toFixed(2)}%`;
const momentumScore = (value) => value == null ? "—" : `${Number(value).toFixed(1)}/100`;
const timeAgo = (iso) => {
  if (!iso) return "—";
  const ms = Date.now() - new Date(iso).getTime();
  if (!Number.isFinite(ms)) return "—";
  if (ms < 60000) return `${Math.max(0, Math.round(ms / 1000))} s temu`;
  if (ms < 3600000) return `${Math.round(ms / 60000)} min temu`;
  return `${Math.round(ms / 3600000)} h temu`;
};
const pretty = (v) => v == null ? "—" : String(v).replaceAll("_"," ");
const setState = (el, text, kind="") => { el.className = `panel-state ${kind}`; el.textContent = text; };
const show = (el) => el.classList.remove("hidden");
const hide = (el) => el.classList.add("hidden");

function setGlobalStatus(kind, text) {
  const el = $("data-status");
  el.className = `status-pill status-${kind}`;
  el.innerHTML = `<span class="dot"></span>${text}`;
}

function renderOverview(market, regime) {
  state.market = market; state.regime = regime;
  const platforms = Object.fromEntries((market?.platforms || []).map(x => [x.platform, x]));
  const pc = platforms.pc, ps = platforms.ps;
  $("pc-index").textContent = pc?.current_index == null ? "—" : Number(pc.current_index).toFixed(1);
  $("ps-index").textContent = ps?.current_index == null ? "—" : Number(ps.current_index).toFixed(1);
  $("pc-momentum").textContent = `Momentum: ${momentumScore(pc?.current_momentum_percent)}${pc?.is_stale ? " • STALE" : ""}`;
  $("ps-momentum").textContent = `Momentum: ${momentumScore(ps?.current_momentum_percent)}${ps?.is_stale ? " • STALE" : ""}`;
  $("regime").textContent = pretty(regime?.current_state);
  $("regime-confidence").textContent = regime?.confidence == null ? `Status: ${pretty(regime?.status)}` : `Confidence: ${regime.confidence}/100`;
  $("quality").textContent = pretty(regime?.data_quality || market?.quality ? (regime?.data_quality || "available") : "—");
  const stale = (pc?.is_stale || ps?.is_stale || regime?.current_state === "STALE_DATA");
  $("quality-meta").textContent = stale ? "Dane są nieświeże" : `Coverage: ${pretty(regime?.input_coverage || market?.regime_status || "—")}`;
  const timestamps = [market?.as_of, regime?.as_of].filter(Boolean);
  $("last-updated").textContent = timestamps.length ? `As of ${new Date(timestamps.sort().at(-1)).toLocaleString("pl-PL")}` : "—";
}

function renderSignals(data) {
  state.signals = data?.signals || [];
  const stateEl = $("signals-state"), wrap = $("signals-table-wrap"), body = $("signals-body");
  if (!state.signals.length) { hide(wrap); setState(stateEl, data?.status ? `Brak sygnałów • status: ${pretty(data.status)}` : "Brak danych", "empty-state"); return; }
  hide(stateEl); show(wrap);
  body.innerHTML = state.signals.slice(0, 12).map((s, i) => {
    const action = s.action || "—", risk = s.risk || "—";
    return `<tr data-index="${i}">
      <td><div class="player-cell"><span class="player-name">${escapeHtml(s.player_id || "Market")}</span><span class="player-id">${escapeHtml(s.signal_type || "")}</span></div></td>
      <td>${pretty(s.platform)}</td>
      <td class="action action-${String(action).toLowerCase()}">${action}</td>
      <td><span class="score">${s.score}</span><div class="bar"><i style="width:${s.score}%"></i></div></td>
      <td>${s.confidence}/100</td>
      <td class="risk risk-${String(risk).toLowerCase()}">${risk}</td>
      <td>${money(s.current_price)}</td>
      <td>${pretty(s.expected_direction)}${s.expected_move_percent == null ? "" : ` ${pct(s.expected_move_percent)}`}</td>
      <td>${pretty(s.time_horizon)}</td>
      <td title="${escapeHtml(s.reason || "")}">${escapeHtml(shorten(s.reason || "—", 70))}</td>
    </tr>`;
  }).join("");
  [...body.querySelectorAll("tr")].forEach(row => row.addEventListener("click", () => {
    const signal = state.signals[Number(row.dataset.index)];
    if (signal?.player_id && signal.platform) loadPlayer(signal.player_id, signal.platform);
  }));
}

function renderAnomalies(data) {
  state.anomalies = data?.anomalies || [];
  const el = $("anomalies-list"), stateEl = $("anomalies-state");
  if (!state.anomalies.length) { hide(el); setState(stateEl, data?.status ? `Brak anomalii • status: ${pretty(data.status)}` : "Brak danych", "empty-state"); return; }
  hide(stateEl); show(el);
  const sorted = [...state.anomalies].sort((a,b) => (b.anomaly_score||0)-(a.anomaly_score||0)).slice(0,8);
  el.innerHTML = sorted.map(a => {
    const confidence = a.confidence == null ? "—" : `${a.confidence}/100`;
    const confidenceClass = a.confidence != null && a.confidence < 60 ? "confidence-low" : "confidence-normal";
    const playerLabel = a.player_id == null ? "Player/card ID unavailable" : String(a.player_id);
    const platformLabel = a.platform == null ? "Platform: unknown" : `Platform: ${pretty(a.platform)}`;
    return `<div class="list-item">
      <div class="list-top"><span class="list-title">${escapeHtml(playerLabel)}</span><div class="anomaly-badges"><span class="tag severity-${a.severity}">Severity: ${pretty(a.severity)}</span><span class="tag ${confidenceClass}">Confidence: ${confidence}</span></div></div>
      <div class="list-meta">${escapeHtml(platformLabel)} • ${pretty(a.anomaly_type)} • magnitude: ${a.deviation ?? "—"}</div>
      <div class="list-note">Severity and trading confidence are separate signals.</div>
    </div>`;
  }).join("");
}

function renderEvents(data) {
  state.events = data?.events || [];
  const el = $("events-list"), stateEl = $("events-state");
  if (!state.events.length) { hide(el); setState(stateEl, data?.status ? `Brak eventów • status: ${pretty(data.status)}` : "Brak danych", "empty-state"); return; }
  hide(stateEl); show(el);
  el.innerHTML = state.events.slice(0,8).map(e => `<div class="list-item">
    <div class="list-top"><span class="list-title">${pretty(e.event_type)}</span><span class="tag severity-${e.severity}">${pretty(e.severity)}</span></div>
    <div class="list-meta">${pretty(e.platform || (e.platforms_involved||[]).join("/"))} • ${pretty(e.direction)} • magnitude: ${e.magnitude == null ? "—" : `${e.magnitude}${e.magnitude_unit ? " " + e.magnitude_unit : ""}`} • confidence: ${e.confidence ?? "—"}/100</div>
  </div>`).join("");
}

async function loadDashboard() {
  setGlobalStatus("loading", "Ładowanie danych");
  const results = await Promise.allSettled([
    api("/api/features/market"),
    api("/api/regimes/market"),
    api("/api/signals?limit=12"),
    api("/api/anomalies/market"),
    api("/api/events/market?lookback_hours=24")
  ]);
  const [market, regime, signals, anomalies, events] = results;
  let failures = 0;
  if (market.status === "fulfilled") renderOverview(market.value, regime.status === "fulfilled" ? regime.value : null); else failures++;
  if (regime.status === "fulfilled" && market.status !== "fulfilled") renderOverview(null, regime.value); else if (regime.status === "rejected") failures++;
  if (signals.status === "fulfilled") renderSignals(signals.value); else { failures++; setState($("signals-state"), `Nie udało się pobrać sygnałów: ${signals.reason.message}`, "error-state"); }
  if (anomalies.status === "fulfilled") renderAnomalies(anomalies.value); else { failures++; setState($("anomalies-state"), `Nie udało się pobrać anomalii: ${anomalies.reason.message}`, "error-state"); }
  if (events.status === "fulfilled") renderEvents(events.value); else { failures++; setState($("events-state"), `Nie udało się pobrać eventów: ${events.reason.message}`, "error-state"); }
  if (failures === 0) setGlobalStatus("ok", "Dane dostępne");
  else if (failures < 5) setGlobalStatus("warn", `Częściowe dane • ${failures} błędów`);
  else setGlobalStatus("error", "API niedostępne");
}

async function loadPlayer(playerId, platform) {
  $("player-title").textContent = playerId;
  $("player-platform").textContent = platform.toUpperCase();
  hide($("player-state")); show($("player-detail"));
  $("player-price").textContent = "…"; $("player-observations").textContent = "…"; $("player-freshness").textContent = "…"; $("player-range").textContent = "…";
  const [features, signals, anomalies] = await Promise.allSettled([
    api(`/api/features/players/${encodeURIComponent(playerId)}/${platform}`),
    api(`/api/signals/players/${encodeURIComponent(playerId)}/${platform}`),
    api(`/api/anomalies/players/${encodeURIComponent(playerId)}/${platform}`)
  ]);
  if (features.status === "fulfilled") {
    const f = features.value;
    $("player-price").textContent = money(f.latest_price);
    $("player-observations").textContent = f.observation_count_24h ?? "—";
    $("player-freshness").textContent = f.freshness_seconds == null ? "—" : `${Math.round(f.freshness_seconds)} s${f.is_stale ? " • STALE" : ""}`;
    $("player-range").textContent = f.price_range_position_percent == null ? "—" : `${f.price_range_position_percent.toFixed(1)}%`;
  } else $("player-price").textContent = "Błąd API";
  const signal = signals.status === "fulfilled" ? (signals.value.signals || [])[0] : null;
  $("player-signal").innerHTML = signal ? `<strong>${signal.action} • score ${signal.score} • confidence ${signal.confidence}/100 • risk ${signal.risk}</strong><br>${escapeHtml(signal.reason || "Brak powodu.")}` : `<span>Brak sygnału • ${signals.status === "fulfilled" ? pretty(signals.value.status) : "API error"}</span>`;
  renderConditions("entry-conditions", signal?.entry_conditions);
  renderConditions("invalidation-conditions", signal?.invalidation_conditions);
  renderEvidence("player-evidence", signal?.evidence);
  renderEvidence("player-anomalies", anomalies.status === "fulfilled" ? (anomalies.value.anomalies || []).map(a => ({metric:a.anomaly_type, note:`score ${a.anomaly_score}, severity ${a.severity}, confidence ${a.confidence}`, observed_at:a.detected_at})) : null);
  const platformEvents = state.events.filter(e => e.platform === platform || (e.platforms_involved || []).includes(platform));
  renderEvidence("player-events", platformEvents.length ? platformEvents.map(e => ({metric:e.event_type, value:e.magnitude == null ? "—" : `${e.magnitude}${e.magnitude_unit ? " " + e.magnitude_unit : ""}`, note:`${e.direction} • severity ${e.severity} • confidence ${e.confidence ?? "—"}`, observed_at:e.detected_at})) : null);
}

function renderConditions(id, items) {
  const el = $(id); el.innerHTML = items?.length ? items.map(x => `<li>${escapeHtml(x)}</li>`).join("") : "<li>Brak danych.</li>";
}
function renderEvidence(id, items) {
  const el = $(id); el.innerHTML = items?.length ? items.slice(0,8).map(x => `<div class="evidence"><strong>${escapeHtml(x.metric || "Evidence")}</strong> • ${escapeHtml(String(x.value ?? "—"))}<small>${escapeHtml(x.note || "")} • ${x.observed_at ? new Date(x.observed_at).toLocaleString("pl-PL") : "—"}</small></div>`).join("") : `<div class="not-available">Brak danych evidence.</div>`;
}
function escapeHtml(v) { const map = {"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","\'":"&#39;"}; return String(v).replace(/[&<>"\']/g, c => map[c]); }
function shorten(v,n){ return v.length>n ? `${v.slice(0,n-1)}…` : v; }

$("refresh-btn").addEventListener("click", loadDashboard);
loadDashboard();
