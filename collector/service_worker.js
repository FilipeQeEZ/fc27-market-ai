const API_URL = "http://127.0.0.1:8000/api/collector/futbin/market-player-list";

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type !== "capture-market-player-list") {
    return false;
  }

  fetch(API_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(message.payload),
  }).then(async (response) => {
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
      sendResponse({
        ok: false,
        code,
        message: label ? `${label}: ${description}` : description,
        data: null,
      });
      return;
    }

    if (data.parser_status === "invalid_quality") {
      sendResponse({
        ok: false,
        code: "invalid_quality",
        message: "The page was parsed, but its quality report is invalid.",
        data,
      });
      return;
    }
    sendResponse({ ok: true, data });
  }).catch((error) => {
    sendResponse({
      ok: false,
      code: "backend_unreachable",
      message: `Local backend is unreachable: ${error.message || String(error)}`,
      data: null,
    });
  });

  return true;
});
