const SUPPORTED_PAGE = /^https:\/\/www\.futbin\.com\/27\/market-player-list\/?(?:\?.*)?$/i;

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type !== "capture-current-dom") {
    return false;
  }
  if (!SUPPORTED_PAGE.test(window.location.href)) {
    sendResponse({ ok: false, code: "invalid_page", message: "Open FUTBIN /27/market-player-list first." });
    return false;
  }

  sendResponse({
    ok: true,
    payload: {
      url: window.location.href,
      captured_at: new Date().toISOString(),
      capture_id: crypto.randomUUID(),
      title: document.title,
      html: document.documentElement.outerHTML,
    },
  });
  return false;
});
