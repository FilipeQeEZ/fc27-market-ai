const captureButton = document.querySelector("#capture");
const startButton = document.querySelector("#start-auto");
const stopButton = document.querySelector("#stop-auto");
const intervalInput = document.querySelector("#interval");
const captureTypeInput = document.querySelector("#capture-type");
const message = document.querySelector("#message");

function show(text, kind = "") {
  message.textContent = text;
  message.dataset.kind = kind;
}

function intervalLabel(seconds) {
  return seconds % 60 === 0 ? `${seconds / 60} min` : `${seconds} sec`;
}

function render(state = {}) {
  const running = state.autoCaptureEnabled === true;
  const interval = Number.isInteger(state.intervalSeconds) ? state.intervalSeconds : 300;
  document.querySelector("#auto-status").textContent = running ? "Running" : "Stopped";
  document.querySelector("#interval-status").textContent = intervalLabel(interval);
  intervalInput.value = String(interval);
  if (["market-player-list", "priceranges", "market"].includes(state.captureType)) {
    captureTypeInput.value = state.captureType;
  }
  document.querySelector("#last-capture").textContent = state.lastCaptureAt
    ? new Date(state.lastCaptureAt).toLocaleTimeString()
    : "—";
  document.querySelector("#last-result").textContent = state.lastResult
    ? (state.lastResult === "success" ? "Success" : "Error")
    : "—";
  document.querySelector("#records").textContent = String(state.records || 0);
  document.querySelector("#rejected").textContent = String(state.rejected || 0);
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
  show("Starting auto capture...");
  try {
    const result = await send({
      type: "start-auto-capture",
      intervalSeconds,
      captureType: captureTypeInput.value,
    });
    await refreshStatus();
    if (!result?.ok) {
      show(result?.message || "Auto capture did not start.", "error");
    } else if (result.firstCapture && !result.firstCapture.ok) {
      show(`Auto capture is running. ${result.firstCapture.message}`, "error");
    } else {
      show("Auto capture is running. The first capture was attempted now.", "success");
    }
  } catch (error) {
    show(`Auto capture could not start: ${error.message || String(error)}`, "error");
  } finally {
    startButton.disabled = false;
  }
});

stopButton.addEventListener("click", async () => {
  stopButton.disabled = true;
  try {
    await send({ type: "stop-auto-capture" });
    await refreshStatus();
    show("Auto capture stopped. Its alarm was removed.", "success");
  } catch (error) {
    show(`Auto capture could not stop: ${error.message || String(error)}`, "error");
  } finally {
    stopButton.disabled = false;
  }
});

refreshStatus();
