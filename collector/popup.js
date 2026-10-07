const button = document.querySelector("#capture");
const status = document.querySelector("#status");

function show(message, kind = "") {
  status.textContent = message;
  status.dataset.kind = kind;
}

button.addEventListener("click", async () => {
  button.disabled = true;
  show("Capturing...");

  try {
    const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    if (!tab?.id) {
      throw new Error("No active browser tab was found.");
    }

    const [capture] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => ({
        url: window.location.href,
        captured_at: new Date().toISOString(),
        title: document.title,
        html: document.documentElement.outerHTML,
      }),
    });
    if (!capture?.result?.html) {
      throw new Error("The active tab did not provide a document HTML snapshot.");
    }

    const result = await chrome.runtime.sendMessage({
      type: "capture-market-player-list",
      payload: capture.result,
    });

    if (!result?.ok) {
      const counts = result?.data?.quality;
      const countText = counts
        ? ` Parsed ${result.data.records.length} records, rejected ${counts.rejected_rows} rows.`
        : "";
      show(`${result?.message || "Capture failed."}${countText}`, "error");
      return;
    }

    const quality = result.data.quality;
    show(
      `Success. Parsed ${result.data.records.length} records, rejected ${quality.rejected_rows} rows.`,
      "success",
    );
  } catch (error) {
    show(`Capture failed: ${error.message || String(error)}`, "error");
  } finally {
    button.disabled = false;
  }
});
