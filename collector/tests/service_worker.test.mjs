import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { randomUUID } from "node:crypto";
import { runInNewContext } from "node:vm";
import test from "node:test";

const workerSource = await readFile(new URL("../service_worker.js", import.meta.url), "utf8");
const contentSource = await readFile(new URL("../content.js", import.meta.url), "utf8");
const alarmName = "fc27-market-collector-schedule";
const sources = ["market-player-list", "priceranges", "market"];
const pageFor = (source) => `https://www.futbin.com/27/${source}`;

function createWorker(initialUrl = pageFor("market-player-list"), responseFactory = null) {
  const storage = {};
  const alarms = new Map();
  let messageListener;
  let alarmListener;
  let fetchCount = 0;
  let pageMessageCount = 0;
  let tabsUpdatedListener;
  let lastRequest;
  let lastUrl;
  const tab = { id: 42, url: initialUrl };
  const chrome = {
    runtime: { onMessage: { addListener: (listener) => { messageListener = listener; } } },
    storage: { local: {
      async get(keys) { return Object.fromEntries(keys.filter((key) => key in storage).map((key) => [key, storage[key]])); },
      async set(values) { Object.assign(storage, values); },
    } },
    alarms: {
      onAlarm: { addListener: (listener) => { alarmListener = listener; } },
      create(name, options) { alarms.set(name, options); },
      async clear(name) { return alarms.delete(name); },
    },
    tabs: {
      onUpdated: { addListener(listener) { tabsUpdatedListener = listener; } },
      async query() { return [tab]; },
      async get(tabId) { if (tabId !== tab.id) throw new Error("missing tab"); return tab; },
      async update(tabId, update) { if (tabId !== tab.id) throw new Error("missing tab"); tab.url = update.url; return tab; },
      async sendMessage(_tabId, message) {
        pageMessageCount += 1;
        return { ok: true, payload: {
          url: tab.url, page_type: message.captureType, captured_at: new Date().toISOString(),
          capture_id: randomUUID(), title: "FUTBIN", html: "<html>captured DOM</html>",
        } };
      },
    },
    scripting: { async executeScript() {} },
  };
  const fetch = async (url, options) => {
    fetchCount += 1;
    lastUrl = url;
    lastRequest = options?.body ? JSON.parse(options.body) : null;
    return responseFactory ? responseFactory({ url, options, fetchCount, lastRequest }) : {
      ok: true, status: 200,
      async json() { return { success: true, parser_status: "success", accepted: 4, rejected: 0, quality: { is_valid: true, accepted_rows: 4, rejected_rows: 0 } }; },
    };
  };
  runInNewContext(workerSource, { chrome, fetch, crypto: { randomUUID }, console, URL, setTimeout: (callback) => callback() });
  function send(message) {
    return new Promise((resolve) => {
      const keepOpen = messageListener(message, {}, resolve);
      if (keepOpen !== true) resolve(undefined);
    });
  }
  return {
    send,
    async fireAlarm() { await alarmListener({ name: alarmName }); },
    async fireBackfillPageComplete() { await tabsUpdatedListener?.(tab.id, { status: "complete" }); },
    storage, alarms, tab,
    get fetchCount() { return fetchCount; },
    get pageMessageCount() { return pageMessageCount; },
    get lastRequest() { return lastRequest; },
    get lastUrl() { return lastUrl; },
  };
}

test("historical backfill is explicit and navigates only to the selected FC27 player URL", async () => {
  const playerUrl = "https://www.futbin.com/27/player/506/kika-nazareth";
  let requestIndex = 0;
  const worker = createWorker(pageFor("market"), async ({ url }) => {
    requestIndex += 1;
    if (url.endsWith("/runs")) return { ok: true, status: 200, async json() { return { run_id: "run-1", selected_ids: ["506"] }; } };
    if (url.endsWith("/runs/run-1/next")) return { ok: true, status: 200, async json() { return { run: { status: "running" }, next_card: { player_id: "506", player_name: "Kika", url: playerUrl, ordinal: 1 } }; } };
    throw new Error(`Unexpected backfill URL ${url}`);
  });
  const result = await worker.send({ type: "start-historical-backfill" });
  assert.equal(result.ok, true);
  assert.equal(result.cardsRequested, 1);
  assert.equal(worker.storage.historicalBackfillStatus, "running");
  assert.equal(worker.tab.url, playerUrl);
  assert.equal(requestIndex, 2);
});

test("historical backfill rejects arbitrary page URLs returned by the backend", async () => {
  const worker = createWorker(pageFor("market"), async ({ url }) => {
    if (url.endsWith("/runs")) return { ok: true, status: 200, async json() { return { run_id: "run-2", selected_ids: ["506"] }; } };
    if (url.endsWith("/runs/run-2/next")) return { ok: true, status: 200, async json() { return { run: { status: "running" }, next_card: { player_id: "506", player_name: "Kika", url: "https://example.com/27/player/506", ordinal: 1 } }; } };
    return { ok: true, status: 200, async json() { return {}; } };
  });
  await worker.send({ type: "start-historical-backfill" });
  assert.equal(worker.tab.url, pageFor("market"));
  assert.equal(worker.alarms.has("fc27-historical-backfill-next-card"), true);
});

test("start validates the 60 second minimum and starts the fixed source queue", async () => {
  const worker = createWorker(pageFor("market"));
  worker.alarms.set("fc27-market-player-list-auto", { periodInMinutes: 5 });
  const invalid = await worker.send({ type: "start-auto-capture", intervalSeconds: 59 });
  assert.equal(invalid.ok, false);
  assert.equal(worker.alarms.has("fc27-market-player-list-auto"), true);
  assert.equal(worker.fetchCount, 0);

  const started = await worker.send({ type: "start-auto-capture", intervalSeconds: 60 });
  assert.equal(started.ok, true);
  assert.equal(worker.storage.autoCaptureEnabled, true);
  assert.equal(worker.storage.currentSource, sources[0]);
  assert.equal(worker.tab.url, pageFor(sources[0]));
  assert.equal(worker.alarms.get(alarmName).delayInMinutes, 1);
  assert.equal(worker.alarms.has("fc27-market-player-list-auto"), false);
  assert.equal(worker.fetchCount, 0);
});

test("scheduled captures rotate through only the three exact FUTBIN pages", async () => {
  const worker = createWorker();
  await worker.send({ type: "start-auto-capture", intervalSeconds: 60 });
  for (const [index, source] of sources.entries()) {
    await worker.fireAlarm();
    assert.equal(worker.fetchCount, index + 1);
    assert.equal(worker.tab.url, pageFor(sources[(index + 1) % sources.length]));
    assert.ok(worker.lastUrl.includes(source === "market-player-list" ? "/market-player-list" : `/${source}`));
    assert.equal(worker.alarms.get(alarmName).delayInMinutes, 1);
  }
  assert.equal(worker.storage.currentSource, sources[0]);
  assert.equal(Object.keys(worker.storage.sourceStatus).length, 3);
  for (const source of sources) {
    assert.ok(worker.storage.sourceStatus[source].lastSuccessfulCapture);
    assert.equal(worker.storage.sourceStatus[source].qualityValid, true);
    assert.equal(typeof worker.storage.sourceStatus[source].lastCaptureDurationMs, "number");
  }
});

test("stop clears scheduling and no later capture runs", async () => {
  const worker = createWorker();
  await worker.send({ type: "start-auto-capture", intervalSeconds: 300 });
  const stopped = await worker.send({ type: "stop-auto-capture" });
  await worker.fireAlarm();
  assert.equal(stopped.running, false);
  assert.equal(worker.alarms.has(alarmName), false);
  assert.equal(worker.storage.autoCaptureEnabled, false);
  assert.equal(worker.fetchCount, 0);
});

test("manual capture still uses the current page and M2.1 request contract", async () => {
  const worker = createWorker();
  const result = await worker.send({ type: "manual-capture" });
  assert.equal(result.ok, true);
  assert.equal(worker.pageMessageCount, 1);
  assert.equal(worker.fetchCount, 1);
  assert.equal(worker.storage.lastResult, "success");
  assert.equal(worker.storage.records, 4);
  assert.equal(worker.lastUrl, "http://127.0.0.1:8000/api/collector/futbin/market-player-list");
  assert.equal("page_type" in worker.lastRequest, false);
});

test("manual context capture supports its matching whitelist page", async () => {
  const worker = createWorker(pageFor("priceranges"));
  const result = await worker.send({ type: "manual-capture", captureType: "priceranges" });
  assert.equal(result.ok, true);
  assert.equal(worker.lastRequest.page_type, "priceranges");
  assert.ok(worker.lastUrl.endsWith("/priceranges"));
});

test("manual capture can proceed independently while an automatic request is pending", async () => {
  let releaseAutomatic;
  let signalAutomaticStarted;
  const automaticStarted = new Promise((resolve) => { signalAutomaticStarted = resolve; });
  const worker = createWorker(pageFor(sources[0]), ({ fetchCount }) => {
    if (fetchCount === 1) {
      return new Promise((resolve) => { releaseAutomatic = resolve; signalAutomaticStarted(); });
    }
    return { ok: true, status: 200, async json() { return { success: true, accepted: 1, rejected: 0 }; } };
  });
  await worker.send({ type: "start-auto-capture", intervalSeconds: 60 });
  const automaticCapture = worker.fireAlarm();
  await automaticStarted;
  const manual = await worker.send({ type: "manual-capture", captureType: sources[0] });
  assert.equal(manual.ok, true);
  assert.equal(worker.fetchCount, 2);
  releaseAutomatic({ ok: true, status: 200, async json() { return { success: true, accepted: 1, rejected: 0 }; } });
  await automaticCapture;
});

test("start rejects arbitrary page URLs and does not navigate them", async () => {
  const worker = createWorker("https://example.com/private");
  const result = await worker.send({ type: "start-auto-capture", intervalSeconds: 60 });
  assert.equal(result.ok, false);
  assert.equal(worker.tab.url, "https://example.com/private");
  assert.equal(worker.fetchCount, 0);
});

test("transient HTTP failure retries once with the same capture ID then rotates", async () => {
  const seenCaptureIds = [];
  const seenBodies = [];
  const worker = createWorker(pageFor(sources[0]), async ({ lastRequest, options, fetchCount }) => {
    seenCaptureIds.push(lastRequest.capture_id);
    seenBodies.push(options.body);
    return fetchCount === 1
      ? { ok: false, status: 503, async json() { return { detail: { message: "temporarily unavailable" } }; } }
      : { ok: true, status: 200, async json() { return { success: true, accepted: 2, rejected: 0, quality: { is_valid: true, accepted_rows: 2, rejected_rows: 0 } }; } };
  });
  await worker.send({ type: "start-auto-capture", intervalSeconds: 60 });
  await worker.fireAlarm();
  assert.equal(worker.fetchCount, 2);
  assert.equal(seenCaptureIds[0], seenCaptureIds[1]);
  assert.equal(seenBodies[0], seenBodies[1]);
  assert.equal(worker.storage.currentSource, sources[1]);
  assert.equal(worker.tab.url, pageFor(sources[1]));
  assert.equal(worker.storage.sourceStatus[sources[0]].lastError, null);
});

test("exhausted source failure is recorded and does not block the next source", async () => {
  const worker = createWorker(pageFor(sources[0]), async () => ({
    ok: false, status: 503, async json() { return { detail: { message: "service unavailable" } }; },
  }));
  await worker.send({ type: "start-auto-capture", intervalSeconds: 60 });
  await worker.fireAlarm();
  assert.equal(worker.fetchCount, 2);
  assert.equal(worker.storage.sourceStatus[sources[0]].lastFailedCapture !== undefined, true);
  assert.match(worker.storage.sourceStatus[sources[0]].lastError, /service unavailable/);
  assert.equal(worker.storage.currentSource, sources[1]);
  assert.equal(worker.tab.url, pageFor(sources[1]));
});

test("non-transient 429 response is not retried", async () => {
  const worker = createWorker(pageFor(sources[0]), async () => ({
    ok: false, status: 429, async json() { return { detail: { message: "rate limited" } }; },
  }));
  await worker.send({ type: "start-auto-capture", intervalSeconds: 60 });
  await worker.fireAlarm();
  assert.equal(worker.fetchCount, 1);
  assert.equal(worker.storage.currentSource, sources[1]);
});

test("content script captures DOM only on the exact selected page", () => {
  let listener;
  let response;
  const chrome = { runtime: { onMessage: { addListener: (callback) => { listener = callback; } } } };
  const document = { title: "Fixture", documentElement: { outerHTML: "<html>DOM</html>" } };
  runInNewContext(contentSource, { chrome, document, window: { location: { href: pageFor(sources[0]) } }, crypto: { randomUUID }, Date, URL });
  listener({ type: "capture-current-dom", captureType: sources[0] }, {}, (value) => { response = value; });
  assert.equal(response.ok, true);
  assert.equal(response.payload.html, "<html>DOM</html>");
  response = undefined;
  runInNewContext(contentSource, { chrome, document, window: { location: { href: "https://www.futbin.com/27/player/506/foo" } }, crypto: { randomUUID }, Date, URL });
  listener({ type: "capture-current-dom", captureType: sources[0] }, {}, (value) => { response = value; });
  assert.equal(response.ok, false);
});

test("content script captures normal HTML only from a whitelisted FC27 player page", () => {
  let listener;
  const html = "<html><body>player page</body></html>";
  const chrome = { runtime: { onMessage: { addListener(value) { listener = value; } } } };
  runInNewContext(contentSource, {
    chrome, URL, crypto: { randomUUID },
    window: { location: { href: "https://www.futbin.com/27/player/506/kika-nazareth" } },
    document: { title: "Player", documentElement: { outerHTML: html } },
  });
  let response;
  listener({ type: "capture-current-dom", captureType: "historical-player" }, {}, (value) => { response = value; });
  assert.equal(response.ok, true);
  assert.equal(response.payload.html, html);

  const invalidChrome = { runtime: { onMessage: { addListener(value) { listener = value; } } } };
  runInNewContext(contentSource, {
    chrome: invalidChrome, URL, crypto: { randomUUID },
    window: { location: { href: "https://example.com/27/player/506" } },
    document: { title: "Other", documentElement: { outerHTML: html } },
  });
  listener({ type: "capture-current-dom", captureType: "historical-player" }, {}, (value) => { response = value; });
  assert.equal(response.ok, false);
});
