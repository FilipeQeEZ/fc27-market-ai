const PAGE_PATHS = {
  "market-player-list": "/27/market-player-list",
  priceranges: "/27/priceranges",
  market: "/27/market",
};

function validHistoricalPlayerUrl(value) {
  const url = new URL(value);
  return url.protocol === "https:" && url.hostname === "www.futbin.com"
    && url.port === "" && url.username === "" && url.password === ""
    && /^\/27\/player\/\d+(?:\/[^/?#]+)?\/?$/.test(url.pathname)
    && !url.search && !url.hash;
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type !== "capture-current-dom") {
    return false;
  }
  const currentUrl = new URL(window.location.href);
  if (message.captureType === "historical-player") {
    if (!validHistoricalPlayerUrl(window.location.href)) {
      sendResponse({ ok: false, code: "invalid_page", message: "Open a whitelisted FUTBIN FC27 player page." });
      return false;
    }
    sendResponse({ ok: true, payload: {
      url: window.location.href, captured_at: new Date().toISOString(),
      title: document.title, html: document.documentElement.outerHTML,
    } });
    return false;
  }
  const expectedPath = PAGE_PATHS[message.captureType];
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
