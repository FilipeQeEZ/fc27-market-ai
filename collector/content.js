const PAGE_PATHS = {
  "market-player-list": "/27/market-player-list",
  priceranges: "/27/priceranges",
  market: "/27/market",
};

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type !== "capture-current-dom") {
    return false;
  }
  const expectedPath = PAGE_PATHS[message.captureType];
  const currentUrl = new URL(window.location.href);
  if (
    !expectedPath
    || currentUrl.protocol !== "https:"
    || currentUrl.hostname !== "www.futbin.com"
    || ![expectedPath, `${expectedPath}/`].includes(currentUrl.pathname)
  ) {
    sendResponse({
      ok: false,
      code: "invalid_page",
      message: `Open the matching FUTBIN page (${expectedPath || "unsupported page type"}) first.`,
    });
    return false;
  }

  sendResponse({
    ok: true,
    payload: {
      url: window.location.href,
      page_type: message.captureType,
      captured_at: new Date().toISOString(),
      capture_id: crypto.randomUUID(),
      title: document.title,
      html: document.documentElement.outerHTML,
    },
  });
  return false;
});
