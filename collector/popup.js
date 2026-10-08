const captureButton = document.querySelector("#capture");
const startButton = document.querySelector("#start-auto");
const stopButton = document.querySelector("#stop-auto");
const startBackfillButton = document.querySelector("#start-backfill");
const stopBackfillButton = document.querySelector("#stop-backfill");
const intervalInput = document.querySelector("#interval");
const captureTypeInput = document.querySelector("#capture-type");
const message = document.querySelector("#message");
const SOURCE_NAMES = {
  "market-player-list": "Market player list",
  priceranges: "Price ranges",
  market: "Market index",
};

function show(text, kind = "") {
  message.textContent = text;
  message.dataset.kind = kind;
}

function intervalLabel(seconds) {
  return seconds % 60 === 0 ? `${seconds / 60} min` : `${seconds} sec`;
}

function timeLabel(value) {
  return value ? new Date(value).toLocaleString() : "—";
}

function renderSourceStatuses(status = {}) {
  const list = document.querySelector("#source-status");
  list.replaceChildren();
  for (const [source, label] of Object.entries(SOURCE_NAMES)) {
    const details = status[source] || {};
    const item = document.createElement("li");
    const attempt = details.lastAttemptAt
      ? `Last attempt ${timeLabel(details.lastAttemptAt)}; ${details.accepted || 0} accepted / ${details.rejected || 0} rejected; quality ${details.qualityValid === null ? "unknown" : details.qualityValid ? "valid" : "invalid"}; ${details.lastCaptureDurationMs ?? "—"} ms`
      : "No attempts yet";
    item.textContent = `${label}: success ${timeLabel(details.lastSuccessfulCapture)}; failure ${timeLabel(details.lastFailedCapture)}${details.lastFailedError ? ` (${details.lastFailedError})` : ""}; ${attempt}`;
    list.append(item);
  }
}

function render(state = {}) {
  const running = state.autoCaptureEnabled === true;
  const interval = Number.isInteger(state.intervalSeconds) ? state.intervalSeconds : 300;
  document.querySelector("#auto-status").textContent = running ? "Running" : "Stopped";
  document.querySelector("#interval-status").textContent = `${intervalLabel(interval)} per source step`;
  document.querySelector("#current-source").textContent = SOURCE_NAMES[state.currentSource] || "—";
  document.querySelector("#next-source").textContent = `${SOURCE_NAMES[state.nextSource] || "—"}${state.nextCaptureAt ? ` at ${timeLabel(state.nextCaptureAt)}` : ""}`;
  intervalInput.value = String(interval);
  if (Object.hasOwn(SOURCE_NAMES, state.captureType)) captureTypeInput.value = state.captureType;
  document.querySelector("#last-capture").textContent = timeLabel(state.lastCaptureAt);
  document.querySelector("#last-duration").textContent = Number.isFinite(state.lastCaptureDurationMs)
    ? `${state.lastCaptureDurationMs} ms` : "—";
  document.querySelector("#last-result").textContent = state.lastResult
    ? (state.lastResult === "success" ? "Success" : "Error") : "—";
  document.querySelector("#records").textContent = String(state.records || 0);
  document.querySelector("#rejected").textContent = String(state.rejected || 0);
  document.querySelector("#backfill-status").textContent = state.historicalBackfillStatus || "Stopped";
  document.querySelector("#backfill-progress").textContent = `${state.historicalBackfillCardsDone || 0} cards${state.historicalBackfillNextAt ? `; next at ${timeLabel(state.historicalBackfillNextAt)}` : ""}`;
  const lastCard = state.historicalBackfillLastCard;
  document.querySelector("#backfill-last-card").textContent = lastCard ? `${lastCard.playerId}: ${lastCard.status}${lastCard.error ? ` (${lastCard.error})` : ""}` : "—";
  renderSourceStatuses(state.sourceStatus);
  if (state.lastError) show(state.lastError, "error");
}

async function send(messagePayload) {
  return chrome.runtime.sendMessage(messagePayload);
}

captureTypeInput.addEventListener("change", async () => {
  const result = await send({ type: "set-capture-type", captureType: captureTypeInput.value });
  if (!result?.ok) show(result?.message || "Could not change page type.", "error");
});

async function refreshStatus() {
  try {
    const result = await send({ type: "get-capture-state" });
    if (result?.ok) render(result.state);
  } catch (error) {
    show(`Extension worker error: ${error.message || String(error)}`, "error");
  }
  try {
    const response = await fetch("http://127.0.0.1:8000/api/collector/futbin/monitoring/status");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const body = await response.json();
    const list = document.querySelector("#backend-status");
    list.replaceChildren();
    for (const [source, runs] of Object.entries(body.sources || {})) {
      const item = document.createElement("li");
      const success = runs.last_successful_capture;
      const failed = runs.last_failed_capture;
      item.textContent = `${SOURCE_NAMES[source] || source}: success ${success ? timeLabel(success.observed_at) : "—"}; failure ${failed ? `${timeLabel(failed.observed_at)} (${failed.status}, ${failed.accepted_rows} accepted / ${failed.rejected_rows} rejected${failed.error_message ? `, ${failed.error_message}` : ""})` : "—"}`;
      list.append(item);
    }
  } catch (_error) {
    document.querySelector("#backend-status").textContent = "Backend status unavailable.";
  }
}

captureButton.addEventListener("click", async () => {
  captureButton.disabled = true;
  show("Capturing...");
  try {
    const result = await send({ type: "manual-capture", captureType: captureTypeInput.value });
    await refreshStatus();
    show(result?.message || "Capture failed.", result?.ok ? "success" : "error");
  } catch (error) {
    show(`Capture failed: ${error.message || String(error)}`, "error");
  } finally {
    captureButton.disabled = false;
  }
});

startButton.addEventListener("click", async () => {
  const intervalSeconds = Number(intervalInput.value);
  if (!Number.isInteger(intervalSeconds) || intervalSeconds < 60 || intervalSeconds > 86_400) {
    show("Interval must be a whole number from 60 to 86400 seconds.", "error");
    return;
  }
  startButton.disabled = true;
  show("Starting source rotation...");
  try {
    const result = await send({ type: "start-auto-capture", intervalSeconds });
    await refreshStatus();
    if (!result?.ok) show(result?.message || "Collector did not start.", "error");
    else show("Collector is running. It will capture the three sources in rotation.", "success");
  } catch (error) {
    show(`Collector could not start: ${error.message || String(error)}`, "error");
  } finally {
    startButton.disabled = false;
  }
});

stopButton.addEventListener("click", async () => {
  stopButton.disabled = true;
  try {
    await send({ type: "stop-auto-capture" });
    await refreshStatus();
    show("Automatic collection stopped.", "success");
  } catch (error) {
    show(`Collector could not stop: ${error.message || String(error)}`, "error");
  } finally {
    stopButton.disabled = false;
  }
});

startBackfillButton.addEventListener("click", async () => {
  startBackfillButton.disabled = true;
  show("Creating an explicit 50–100 card historical backfill run...");
  try {
    const result = await send({ type: "start-historical-backfill" });
    await refreshStatus();
    if (!result?.ok) show(result?.message || "Backfill did not start.", "error");
    else show(`Historical backfill ${result.runId} started for ${result.cardsRequested} cards. One page is collected per minute.`, "success");
  } catch (error) {
    show(`Backfill could not start: ${error.message || String(error)}`, "error");
  } finally { startBackfillButton.disabled = false; }
});

stopBackfillButton.addEventListener("click", async () => {
  stopBackfillButton.disabled = true;
  try {
    await send({ type: "stop-historical-backfill" });
    await refreshStatus();
    show("Historical backfill stopped.", "success");
  } catch (error) { show(`Backfill could not stop: ${error.message || String(error)}`, "error"); }
  finally { stopBackfillButton.disabled = false; }
});

refreshStatus();
