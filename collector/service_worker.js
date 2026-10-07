const API_URL = "http://127.0.0.1:8000/api/collector/futbin/market-player-list";
const ALARM_NAME = "fc27-market-player-list-auto";
const MIN_INTERVAL_SECONDS = 60;
const MAX_INTERVAL_SECONDS = 86_400;
const SUPPORTED_PAGE = /^https:\/\/www\.futbin\.com\/27\/market-player-list\/?(?:\?.*)?$/i;
let captureInProgress = false;

async function getActiveTab() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  return tab;
}

async function getCaptureState() {
  return chrome.storage.local.get([
    "autoCaptureEnabled", "intervalSeconds", "autoRunId", "lastCaptureAt",
    "lastResult", "lastError", "records", "rejected",
  ]);
}

async function updateLastResult({ ok, message, data = null }) {
  const lastCaptureAt = new Date().toISOString();
  await chrome.storage.local.set({
    lastCaptureAt,
    lastResult: ok ? "success" : "error",
    lastError: ok ? null : message,
    records: data?.records?.length || 0,
    rejected: data?.quality?.rejected_rows || 0,
  });
  return { ok, message, data };
}

async function captureFromActiveTab(runId = null) {
  if (captureInProgress) {
    return updateLastResult({ ok: false, message: "A capture is already in progress." });
  }
  captureInProgress = true;
  try {
    if (runId) {
      const state = await getCaptureState();
      if (!state.autoCaptureEnabled || state.autoRunId !== runId) return null;
    }

    const tab = await getActiveTab();
    if (!tab?.id || !SUPPORTED_PAGE.test(tab.url || "")) {
      return await updateLastResult({
        ok: false,
        message: "Wrong page. Open FUTBIN /27/market-player-list; no HTML was sent.",
      });
    }

    let capture;
    try {
      capture = await chrome.tabs.sendMessage(tab.id, { type: "capture-current-dom" });
    } catch (_error) {
      // A page that was open when the unpacked extension was loaded may not
      // have received its content script yet. Inject only on the allowed page.
      await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content.js"] });
      capture = await chrome.tabs.sendMessage(tab.id, { type: "capture-current-dom" });
    }
    if (!capture?.ok || !capture.payload?.html) {
      return await updateLastResult({
        ok: false,
        message: capture?.message || "The page did not provide a DOM snapshot.",
      });
    }

    if (runId) {
      const state = await getCaptureState();
      if (!state.autoCaptureEnabled || state.autoRunId !== runId) return null;
    }
    return await sendCaptureToBackend(capture.payload);
  } catch (error) {
    return await updateLastResult({
      ok: false,
      message: `Capture failed: ${error.message || String(error)}`,
    });
  } finally {
    captureInProgress = false;
  }
}

async function sendCaptureToBackend(payload) {
  try {
    const response = await fetch(API_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = data.detail;
      const validationMessage = Array.isArray(detail)
        ? detail.map((item) => `${item.loc?.at(-1) || "request"}: ${item.msg}`).join("; ")
        : null;
      const code = detail?.code || (validationMessage ? "validation_error" : "backend_error");
      const description = detail?.message || validationMessage || `Backend returned HTTP ${response.status}.`;
      const label = {
        invalid_page: "Invalid page",
        parser_error: "Parser error",
        invalid_capture_timestamp: "Invalid capture timestamp",
        validation_error: "Invalid capture payload",
      }[code];
      return await updateLastResult({
        ok: false,
        message: label ? `${label}: ${description}` : description,
        data,
      });
    }
    if (data.parser_status === "invalid_quality" || data.success === false) {
      return await updateLastResult({
        ok: false,
        message: "Invalid quality report. The backend did not persist market rows.",
        data,
      });
    }
    return await updateLastResult({ ok: true, message: "Capture completed.", data });
  } catch (error) {
    return await updateLastResult({
      ok: false,
      message: `Local backend is unreachable: ${error.message || String(error)}`,
    });
  }
}

async function startAutoCapture(intervalSeconds) {
  if (!Number.isInteger(intervalSeconds)
      || intervalSeconds < MIN_INTERVAL_SECONDS
      || intervalSeconds > MAX_INTERVAL_SECONDS) {
    return {
      ok: false,
      code: "invalid_interval",
      message: `Interval must be an integer from ${MIN_INTERVAL_SECONDS} to ${MAX_INTERVAL_SECONDS} seconds.`,
    };
  }

  const runId = crypto.randomUUID();
  await chrome.alarms.clear(ALARM_NAME);
  await chrome.storage.local.set({
    autoCaptureEnabled: true,
    intervalSeconds,
    autoRunId: runId,
  });
  chrome.alarms.create(ALARM_NAME, {
    delayInMinutes: intervalSeconds / 60,
    periodInMinutes: intervalSeconds / 60,
  });

  const firstCapture = await captureFromActiveTab(runId);
  return { ok: true, running: true, intervalSeconds, firstCapture };
}

async function stopAutoCapture() {
  await chrome.storage.local.set({ autoCaptureEnabled: false, autoRunId: null });
  await chrome.alarms.clear(ALARM_NAME);
  return { ok: true, running: false };
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type === "get-capture-state") {
    getCaptureState().then((state) => sendResponse({ ok: true, state }));
    return true;
  }
  if (message?.type === "manual-capture") {
    captureFromActiveTab().then(sendResponse);
    return true;
  }
  if (message?.type === "start-auto-capture") {
    startAutoCapture(Number(message.intervalSeconds)).then(sendResponse);
    return true;
  }
  if (message?.type === "stop-auto-capture") {
    stopAutoCapture().then(sendResponse);
    return true;
  }
  return false;
});

chrome.alarms.onAlarm.addListener(async (alarm) => {
  if (alarm.name !== ALARM_NAME) return;
  const state = await getCaptureState();
  if (!state.autoCaptureEnabled || !state.autoRunId) return;
  await captureFromActiveTab(state.autoRunId);
});
