const API_URLS = {
  "market-player-list": "http://127.0.0.1:8000/api/collector/futbin/market-player-list",
  priceranges: "http://127.0.0.1:8000/api/collector/futbin/priceranges",
  market: "http://127.0.0.1:8000/api/collector/futbin/market",
};
const SOURCE_ORDER = ["market-player-list", "priceranges", "market"];
const SOURCE_URLS = {
  "market-player-list": "https://www.futbin.com/27/market-player-list",
  priceranges: "https://www.futbin.com/27/priceranges",
  market: "https://www.futbin.com/27/market",
};
const ALARM_NAME = "fc27-market-collector-schedule";
const LEGACY_ALARM_NAME = "fc27-market-player-list-auto";
const BACKFILL_API = "http://127.0.0.1:8000/api/historical-backfill";
const BACKFILL_ALARM_NAME = "fc27-historical-backfill-next-card";
const MIN_INTERVAL_SECONDS = 60;
const MAX_INTERVAL_SECONDS = 86_400;
const TRANSIENT_RETRIES = 1;
let autoCaptureInProgress = false;
let manualCaptureInProgress = false;
let historicalCardCaptureInProgress = false;

function isSupportedPage(url, captureType) {
  const expectedUrl = SOURCE_URLS[captureType];
  if (!expectedUrl) return false;
  try {
    const parsed = new URL(url);
    const expected = new URL(expectedUrl);
    return parsed.protocol === "https:" && parsed.hostname === expected.hostname
      && parsed.port === "" && parsed.username === "" && parsed.password === ""
      && parsed.pathname === expected.pathname;
  } catch (_error) {
    return false;
  }
}

async function getCaptureState() {
  return chrome.storage.local.get([
    "autoCaptureEnabled", "intervalSeconds", "autoRunId", "lastCaptureAt",
    "lastResult", "lastError", "records", "rejected", "captureType",
    "currentSource", "nextSource", "sourceStatus", "lastCaptureDurationMs",
    "autoTabId", "retrySource", "retriesRemaining", "nextCaptureAt",
    "historicalBackfillRunId", "historicalBackfillTabId", "historicalBackfillCard",
    "historicalBackfillStatus", "historicalBackfillCardsDone", "historicalBackfillNextAt",
  ]);
}

function isSupportedHistoricalPlayerUrl(value, expectedPlayerId = null) {
  try {
    const parsed = new URL(value);
    const match = parsed.pathname.match(/^\/27\/player\/(\d+)(?:\/[^/?#]+)?\/?$/);
    return parsed.protocol === "https:" && parsed.hostname === "www.futbin.com"
      && parsed.port === "" && parsed.username === "" && parsed.password === ""
      && !parsed.search && !parsed.hash && Boolean(match)
      && (expectedPlayerId === null || match[1] === String(expectedPlayerId));
  } catch (_error) { return false; }
}

function sameSelectedPlayerUrl(actual, selected) {
  try {
    const actualUrl = new URL(actual);
    const selectedUrl = new URL(selected);
    return actualUrl.origin === selectedUrl.origin
      && actualUrl.pathname.replace(/\/+$/, "") === selectedUrl.pathname.replace(/\/+$/, "")
      && !actualUrl.search && !actualUrl.hash;
  } catch (_error) { return false; }
}

async function historicalBackfillStart() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  let current;
  try { current = new URL(tab?.url || ""); } catch (_error) { current = null; }
  if (!tab?.id || current?.hostname !== "www.futbin.com" || current.protocol !== "https:") {
    return { ok: false, message: "Start the explicit backfill from a normal FUTBIN tab." };
  }
  const response = await fetch(`${BACKFILL_API}/runs`, { method: "POST" });
  const run = await response.json().catch(() => ({}));
  if (!response.ok) return { ok: false, message: run.detail || `Backfill run creation failed (HTTP ${response.status}).` };
  await chrome.storage.local.set({
    historicalBackfillRunId: run.run_id, historicalBackfillTabId: tab.id,
    historicalBackfillStatus: "running", historicalBackfillCardsDone: 0,
    historicalBackfillCard: null, historicalBackfillNextAt: null,
  });
  await advanceHistoricalBackfill();
  return { ok: true, runId: run.run_id, cardsRequested: run.selected_ids.length };
}

async function advanceHistoricalBackfill() {
  const state = await getCaptureState();
  if (!state.historicalBackfillRunId || state.historicalBackfillStatus !== "running") return;
  let response;
  try { response = await fetch(`${BACKFILL_API}/runs/${state.historicalBackfillRunId}/next`); }
  catch (error) {
    await chrome.storage.local.set({ historicalBackfillStatus: "error", historicalBackfillError: `Backend unavailable: ${error.message || String(error)}` });
    return;
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    await chrome.storage.local.set({ historicalBackfillStatus: "error", historicalBackfillError: body.detail || `HTTP ${response.status}` });
    return;
  }
  if (!body.next_card) {
    await chrome.storage.local.set({ historicalBackfillStatus: body.run.status, historicalBackfillCard: null, historicalBackfillNextAt: null });
    await chrome.alarms.clear(BACKFILL_ALARM_NAME);
    return;
  }
  const card = body.next_card;
  if (!isSupportedHistoricalPlayerUrl(card.url, card.player_id)) {
    await recordHistoricalFailure(state.historicalBackfillRunId, card, "navigation_error", "Backend returned a non-whitelisted player URL.", 0, 0);
    return;
  }
  const tab = await chrome.tabs.get(state.historicalBackfillTabId).catch(() => null);
  if (!tab) {
    await chrome.storage.local.set({ historicalBackfillStatus: "error", historicalBackfillError: "Backfill tab was closed." });
    return;
  }
  const cardWithStart = { ...card, clientStartedAt: Date.now() };
  await chrome.storage.local.set({ historicalBackfillCard: cardWithStart, historicalBackfillNextAt: null });
  if (tab.url !== card.url) {
    try { await chrome.tabs.update(tab.id, { url: card.url }); }
    catch (error) {
      await recordHistoricalFailure(state.historicalBackfillRunId, card, "navigation_error", error.message || String(error), 0, 0);
    }
  } else await captureHistoricalBackfillCard(tab.id, cardWithStart);
}

async function captureHistoricalBackfillCard(tabId, card) {
  if (historicalCardCaptureInProgress) return;
  historicalCardCaptureInProgress = true;
  const state = await getCaptureState();
  const runId = state.historicalBackfillRunId;
  const startedAt = Date.now();
  try {
    const tab = await chrome.tabs.get(tabId).catch(() => null);
    if (!tab || !isSupportedHistoricalPlayerUrl(tab.url || "", card.player_id)) {
      await recordHistoricalFailure(runId, card, "navigation_error", "The active tab URL did not match the selected card.", Date.now() - startedAt, 0);
      return;
    }
    let capture;
    try {
      capture = await chrome.tabs.sendMessage(tabId, { type: "capture-current-dom", captureType: "historical-player" });
    } catch (_error) {
      await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
      capture = await chrome.tabs.sendMessage(tabId, { type: "capture-current-dom", captureType: "historical-player" });
    }
    if (!capture?.ok || !capture.payload?.html || !sameSelectedPlayerUrl(capture.payload.url || "", card.url)) {
      await recordHistoricalFailure(runId, card, "capture_error", capture?.message || "DOM capture failed or page URL changed.", Date.now() - startedAt, 0);
      return;
    }
    const requestBody = { ...capture.payload, retry_count: 0, duration_ms: Date.now() - (card.clientStartedAt || startedAt) };
    let errorMessage = null;
    for (let attempt = 0; attempt < 2; attempt += 1) {
      try {
        requestBody.retry_count = attempt;
        const response = await fetch(`${BACKFILL_API}/runs/${runId}/cards/${card.player_id}/capture`, {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(requestBody),
        });
        const data = await response.json().catch(() => ({}));
        if (response.ok) {
          await chrome.storage.local.set({
            historicalBackfillCardsDone: (state.historicalBackfillCardsDone || 0) + 1,
            historicalBackfillLastCard: { playerId: card.player_id, status: data.status, accepted: data.accepted_points || 0, rejected: data.rejected_points || 0 },
          });
          await scheduleHistoricalBackfillNext();
          return;
        }
        errorMessage = data.detail || `Backend returned HTTP ${response.status}.`;
        if (response.status < 500 || attempt === 1) break;
      } catch (error) {
        errorMessage = error.message || String(error);
      }
      if (attempt === 0) await new Promise((resolve) => setTimeout(resolve, 1_000));
    }
    await recordHistoricalFailure(runId, card, "network_error", errorMessage || "Backfill capture request failed.", Date.now() - startedAt, 1);
  } catch (error) {
    await recordHistoricalFailure(runId, card, "capture_error", error.message || String(error), Date.now() - startedAt, 0);
  } finally {
    historicalCardCaptureInProgress = false;
  }
}

async function recordHistoricalFailure(runId, card, errorCode, errorReason, durationMs, retryCount) {
  let response;
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      response = await fetch(`${BACKFILL_API}/runs/${runId}/cards/${card.player_id}/failure`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ error_code: errorCode, error_reason: errorReason, duration_ms: durationMs, retry_count: retryCount }),
      });
      if (response.ok) break;
    } catch (_error) { /* one conservative local-backend retry */ }
    if (attempt === 0) await new Promise((resolve) => setTimeout(resolve, 1_000));
  }
  if (!response?.ok) {
    await chrome.storage.local.set({ historicalBackfillStatus: "error", historicalBackfillError: "Could not record the card failure in PostgreSQL; the run was paused." });
    return;
  }
  const acknowledged = await response.json().catch(() => ({}));
  const state = await getCaptureState();
  await chrome.storage.local.set({
    historicalBackfillCardsDone: (state.historicalBackfillCardsDone || 0) + 1,
    historicalBackfillLastCard: { playerId: card.player_id, status: acknowledged.status || "failed", error: errorReason },
  });
  await scheduleHistoricalBackfillNext();
}

async function scheduleHistoricalBackfillNext() {
  const nextAt = new Date(Date.now() + MIN_INTERVAL_SECONDS * 1000).toISOString();
  await chrome.storage.local.set({ historicalBackfillCard: null, historicalBackfillNextAt: nextAt });
  chrome.alarms.create(BACKFILL_ALARM_NAME, { delayInMinutes: MIN_INTERVAL_SECONDS / 60 });
}

async function stopHistoricalBackfill() {
  const state = await getCaptureState();
  if (state.historicalBackfillRunId) {
    await fetch(`${BACKFILL_API}/runs/${state.historicalBackfillRunId}/stop`, { method: "POST" }).catch(() => null);
  }
  await chrome.alarms.clear(BACKFILL_ALARM_NAME);
  await chrome.storage.local.set({ historicalBackfillStatus: "stopped", historicalBackfillCard: null, historicalBackfillNextAt: null });
  return { ok: true, status: "stopped" };
}

async function updateSourceStatus(source, result, durationMs, data = null) {
  const state = await getCaptureState();
  const sourceStatus = { ...(state.sourceStatus || {}) };
  const old = sourceStatus[source] || {};
  const timestamp = new Date().toISOString();
  const quality = data?.quality || {};
  const accepted = data?.accepted ?? quality.accepted_rows ?? data?.parsed_records ?? data?.records?.length ?? 0;
  const rejected = data?.rejected ?? quality.rejected_rows ?? 0;
  sourceStatus[source] = {
    ...old,
    lastAttemptAt: timestamp,
    lastCaptureDurationMs: durationMs,
    accepted,
    rejected,
    qualityValid: typeof quality.is_valid === "boolean" ? quality.is_valid : (result.ok ? true : null),
    ...(result.ok ? { lastSuccessfulCapture: timestamp, lastError: null }
      : { lastFailedCapture: timestamp, lastFailedError: result.message, lastError: result.message }),
  };
  await chrome.storage.local.set({ sourceStatus });
}

async function updateLastResult({ ok, message, data = null, captureType = "market-player-list", durationMs = null, transient = false }) {
  const lastCaptureAt = new Date().toISOString();
  const records = Array.isArray(data?.records) ? data.records.length : data?.parsed_records ?? data?.accepted ?? 0;
  await chrome.storage.local.set({
    lastCaptureAt,
    lastResult: ok ? "success" : "error",
    lastError: ok ? null : message,
    records,
    rejected: data?.quality?.rejected_rows ?? data?.rejected ?? 0,
    lastCaptureDurationMs: durationMs,
  });
  await updateSourceStatus(captureType, { ok, message }, durationMs, data);
  return { ok, message, data, transient };
}

async function getTabForCapture(runId) {
  if (runId) {
    const state = await getCaptureState();
    if (!state.autoCaptureEnabled || state.autoRunId !== runId || !state.autoTabId) return null;
    try { return await chrome.tabs.get(state.autoTabId); } catch (_error) { return null; }
  }
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  return tab;
}

async function captureFromTab(tab, captureType, runId = null) {
  const isAutomatic = Boolean(runId);
  if (isAutomatic ? autoCaptureInProgress : manualCaptureInProgress) {
    return { ok: false, message: "A capture of this kind is already in progress.", transient: true };
  }
  if (isAutomatic) autoCaptureInProgress = true;
  else manualCaptureInProgress = true;
  const startedAt = Date.now();
  try {
    if (runId) {
      const state = await getCaptureState();
      if (!state.autoCaptureEnabled || state.autoRunId !== runId) return null;
    }
    if (!tab?.id || !isSupportedPage(tab.url || "", captureType)) {
      const result = { ok: false, transient: false, message: `Wrong page. Open FUTBIN ${new URL(SOURCE_URLS[captureType]).pathname}; no HTML was sent.` };
      return await updateLastResult({ ...result, captureType, durationMs: Date.now() - startedAt });
    }
    let capture;
    try {
      capture = await chrome.tabs.sendMessage(tab.id, { type: "capture-current-dom", captureType });
    } catch (_error) {
      await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content.js"] });
      capture = await chrome.tabs.sendMessage(tab.id, { type: "capture-current-dom", captureType });
    }
    if (!capture?.ok || !capture.payload?.html) {
      const result = { ok: false, transient: true, message: capture?.message || "The page did not provide a DOM snapshot." };
      return await updateLastResult({ ...result, captureType, durationMs: Date.now() - startedAt });
    }
    return await sendCaptureToBackend(capture.payload, captureType, startedAt);
  } catch (error) {
    const result = { ok: false, transient: true, message: `Capture failed: ${error.message || String(error)}` };
    return await updateLastResult({ ...result, captureType, durationMs: Date.now() - startedAt });
  } finally {
    if (isAutomatic) autoCaptureInProgress = false;
    else manualCaptureInProgress = false;
  }
}

async function sendCaptureToBackend(payload, captureType, startedAt = Date.now()) {
  const requestPayload = { ...payload };
  if (captureType === "market-player-list") delete requestPayload.page_type;
  let lastFailure;
  for (let attempt = 0; attempt <= TRANSIENT_RETRIES; attempt += 1) {
    try {
      const response = await fetch(API_URLS[captureType], {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(requestPayload),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = data.detail;
        const validationMessage = Array.isArray(detail)
          ? detail.map((item) => `${item.loc?.at(-1) || "request"}: ${item.msg}`).join("; ") : null;
        const code = detail?.code || (validationMessage ? "validation_error" : "backend_error");
        const description = detail?.message || validationMessage || `Backend returned HTTP ${response.status}.`;
        const transient = response.status >= 500;
        lastFailure = { ok: false, transient, message: description, data };
        if (transient && attempt < TRANSIENT_RETRIES) {
          await new Promise((resolve) => setTimeout(resolve, 1_000));
          continue;
        }
        return await updateLastResult({ ...lastFailure, captureType, durationMs: Date.now() - startedAt });
      }
      if (data.parser_status === "invalid_quality" || data.success === false) {
        return await updateLastResult({
          ok: false, transient: false,
          message: "Invalid quality report. The backend did not persist market rows.",
          data, captureType, durationMs: Date.now() - startedAt,
        });
      }
      return await updateLastResult({ ok: true, message: "Capture completed.", data, captureType, durationMs: Date.now() - startedAt });
    } catch (error) {
      lastFailure = { ok: false, transient: true, message: `Local backend is unreachable: ${error.message || String(error)}` };
      if (attempt < TRANSIENT_RETRIES) {
        await new Promise((resolve) => setTimeout(resolve, 1_000));
        continue;
      }
    }
  }
  return await updateLastResult({ ...lastFailure, captureType, durationMs: Date.now() - startedAt });
}

function alarmIn(seconds) {
  chrome.alarms.create(ALARM_NAME, { delayInMinutes: seconds / 60 });
}

async function navigateToSource(tabId, source) {
  const url = SOURCE_URLS[source];
  if (!url || !SOURCE_ORDER.includes(source)) return false;
  try {
    await chrome.tabs.update(tabId, { url });
    return true;
  } catch (_error) {
    return false;
  }
}

async function startAutoCapture(intervalSeconds) {
  if (!Number.isInteger(intervalSeconds) || intervalSeconds < MIN_INTERVAL_SECONDS || intervalSeconds > MAX_INTERVAL_SECONDS) {
    return { ok: false, code: "invalid_interval", message: `Interval must be an integer from ${MIN_INTERVAL_SECONDS} to ${MAX_INTERVAL_SECONDS} seconds.` };
  }
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  const existingSource = SOURCE_ORDER.find((source) => isSupportedPage(tab?.url || "", source));
  if (!tab?.id || !existingSource) {
    return { ok: false, code: "invalid_page", message: "Start automatic collection from one of the three supported FUTBIN pages." };
  }
  const runId = crypto.randomUUID();
  await chrome.alarms.clear(ALARM_NAME);
  await chrome.alarms.clear(LEGACY_ALARM_NAME);
  await chrome.storage.local.set({
    autoCaptureEnabled: true,
    intervalSeconds,
    autoRunId: runId,
    autoTabId: tab.id,
    currentSource: "market-player-list",
    nextSource: "market-player-list",
    retrySource: null,
    retriesRemaining: TRANSIENT_RETRIES,
    sourceStatus: (await getCaptureState()).sourceStatus || {},
  });
  if (!await navigateToSource(tab.id, "market-player-list")) {
    await chrome.storage.local.set({ autoCaptureEnabled: false, autoRunId: null, currentSource: null, nextSource: null });
    return { ok: false, code: "navigation_failed", message: "Could not open the scheduled FUTBIN page." };
  }
  const nextCaptureAt = new Date(Date.now() + intervalSeconds * 1000).toISOString();
  await chrome.storage.local.set({ nextCaptureAt });
  alarmIn(intervalSeconds);
  return { ok: true, running: true, intervalSeconds, currentSource: "market-player-list", nextSource: "market-player-list", nextCaptureAt };
}

async function stopAutoCapture() {
  await chrome.storage.local.set({ autoCaptureEnabled: false, autoRunId: null, currentSource: null, nextSource: null, nextCaptureAt: null, retrySource: null });
  await chrome.alarms.clear(ALARM_NAME);
  await chrome.alarms.clear(LEGACY_ALARM_NAME);
  return { ok: true, running: false };
}

async function clearLegacySchedule() {
  await chrome.alarms.clear(LEGACY_ALARM_NAME);
  const state = await getCaptureState();
  if (state.autoCaptureEnabled && !state.currentSource) {
    await chrome.storage.local.set({ autoCaptureEnabled: false, autoRunId: null });
  }
}

async function scheduleNextSource(state, source, retriesRemaining) {
  const nextSource = SOURCE_ORDER[(SOURCE_ORDER.indexOf(source) + 1) % SOURCE_ORDER.length];
  const interval = state.intervalSeconds || MIN_INTERVAL_SECONDS;
  const nextCaptureAt = new Date(Date.now() + interval * 1000).toISOString();
  await chrome.storage.local.set({
    currentSource: nextSource,
    nextSource,
    retrySource: null,
    retriesRemaining: retriesRemaining > 0 ? retriesRemaining : TRANSIENT_RETRIES,
    nextCaptureAt,
  });
  const tab = await chrome.tabs.get(state.autoTabId).catch(() => null);
  if (tab && !isSupportedPage(tab.url || "", nextSource)) {
    const navigated = await navigateToSource(state.autoTabId, nextSource);
    if (!navigated) await updateSourceStatus(nextSource, { ok: false, message: "Could not navigate to the next supported FUTBIN page." }, 0);
  }
  alarmIn(interval);
}

async function runScheduledCapture() {
  const state = await getCaptureState();
  if (!state.autoCaptureEnabled || !state.autoRunId || !state.autoTabId) return;
  const source = state.currentSource || SOURCE_ORDER[0];
  const tab = await chrome.tabs.get(state.autoTabId).catch(() => null);
  if (!tab) {
    await updateSourceStatus(source, { ok: false, message: "Collector tab is no longer available." }, 0);
    return await scheduleNextSource(state, source, 0);
  }
  if (!isSupportedPage(tab.url || "", source)) {
    const navigated = await navigateToSource(tab.id, source);
    if (!navigated) await updateSourceStatus(source, { ok: false, message: "Could not navigate to the scheduled FUTBIN page." }, 0);
    const nextCaptureAt = new Date(Date.now() + state.intervalSeconds * 1000).toISOString();
    await chrome.storage.local.set({ nextCaptureAt });
    alarmIn(state.intervalSeconds);
    return;
  }
  const result = await captureFromTab(tab, source, state.autoRunId);
  await scheduleNextSource(state, source, 0);
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type === "get-capture-state") { getCaptureState().then((state) => sendResponse({ ok: true, state })); return true; }
  if (message?.type === "set-capture-type") {
    if (!Object.hasOwn(API_URLS, message.captureType)) { sendResponse({ ok: false, message: "Choose a supported FUTBIN page type." }); return false; }
    chrome.storage.local.set({ captureType: message.captureType }).then(() => sendResponse({ ok: true })); return true;
  }
  if (message?.type === "manual-capture") {
    const source = Object.hasOwn(API_URLS, message.captureType) ? message.captureType : "market-player-list";
    getTabForCapture(null).then((tab) => captureFromTab(tab, source)).then(sendResponse); return true;
  }
  if (message?.type === "start-auto-capture") { startAutoCapture(Number(message.intervalSeconds)).then(sendResponse); return true; }
  if (message?.type === "stop-auto-capture") { stopAutoCapture().then(sendResponse); return true; }
  if (message?.type === "start-historical-backfill") { historicalBackfillStart().then(sendResponse).catch((error) => sendResponse({ ok: false, message: error.message || String(error) })); return true; }
  if (message?.type === "stop-historical-backfill") { stopHistoricalBackfill().then(sendResponse); return true; }
  return false;
});

chrome.alarms.onAlarm.addListener(async (alarm) => {
  if (alarm.name === ALARM_NAME) await runScheduledCapture();
  if (alarm.name === BACKFILL_ALARM_NAME) await advanceHistoricalBackfill();
});

chrome.tabs.onUpdated?.addListener(async (tabId, changeInfo) => {
  if (changeInfo.status !== "complete") return;
  const state = await getCaptureState();
  const card = state.historicalBackfillCard;
  if (!card || state.historicalBackfillStatus !== "running" || tabId !== state.historicalBackfillTabId) return;
  const tab = await chrome.tabs.get(tabId).catch(() => null);
  if (!tab || !isSupportedHistoricalPlayerUrl(tab.url || "", card.player_id)) return;
  setTimeout(() => captureHistoricalBackfillCard(tabId, card), 5_000);
});

chrome.runtime.onStartup?.addListener(() => { clearLegacySchedule(); });
chrome.runtime.onInstalled?.addListener(() => { clearLegacySchedule(); });
