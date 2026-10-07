import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { randomUUID } from "node:crypto";
import { runInNewContext } from "node:vm";
import test from "node:test";


const workerSource = await readFile(new URL("../service_worker.js", import.meta.url), "utf8");
const contentSource = await readFile(new URL("../content.js", import.meta.url), "utf8");
const alarmName = "fc27-market-player-list-auto";

function createWorker(pageUrl = "https://www.futbin.com/27/market-player-list") {
  const storage = {};
  const alarms = new Map();
  let messageListener;
  let alarmListener;
  let fetchCount = 0;
  let pageMessageCount = 0;
  let lastRequest;

  const chrome = {
    runtime: { onMessage: { addListener: (listener) => { messageListener = listener; } } },
    storage: {
      local: {
        async get(keys) {
          return Object.fromEntries(keys.filter((key) => key in storage).map((key) => [key, storage[key]]));
        },
        async set(values) { Object.assign(storage, values); },
      },
    },
    alarms: {
      onAlarm: { addListener: (listener) => { alarmListener = listener; } },
      create(name, options) { alarms.set(name, options); },
      async clear(name) { return alarms.delete(name); },
    },
    tabs: {
      async query() { return [{ id: 42, url: pageUrl }]; },
      async sendMessage() {
        pageMessageCount += 1;
        return {
          ok: true,
          payload: {
            url: pageUrl,
            captured_at: new Date().toISOString(),
            capture_id: randomUUID(),
            title: "Market list",
            html: "<html>captured current DOM</html>",
          },
        };
      },
    },
    scripting: { async executeScript() {} },
  };
  const fetch = async (_url, options) => {
    fetchCount += 1;
    lastRequest = JSON.parse(options.body);
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          success: true,
          parser_status: "success",
          records: Array.from({ length: 118 }, () => ({})),
          quality: { rejected_rows: 0 },
        };
      },
    };
  };

  runInNewContext(workerSource, { chrome, fetch, crypto: { randomUUID }, console });

  function send(message) {
    return new Promise((resolve) => {
      const keepChannelOpen = messageListener(message, {}, resolve);
      if (keepChannelOpen !== true) resolve(undefined);
    });
  }

  return {
    send,
    async fireAlarm() { await alarmListener({ name: alarmName }); },
    storage,
    alarms,
    get fetchCount() { return fetchCount; },
    get pageMessageCount() { return pageMessageCount; },
    get lastRequest() { return lastRequest; },
  };
}


test("start auto capture validates interval, creates alarm, and captures immediately", async () => {
  const worker = createWorker();
  const invalid = await worker.send({ type: "start-auto-capture", intervalSeconds: 59 });
  assert.equal(invalid.ok, false);
  assert.equal(worker.alarms.size, 0);
  assert.equal(worker.fetchCount, 0);

  const started = await worker.send({ type: "start-auto-capture", intervalSeconds: 300 });
  assert.equal(started.ok, true);
  assert.equal(started.running, true);
  assert.equal(worker.alarms.get(alarmName).periodInMinutes, 5);
  assert.equal(worker.storage.autoCaptureEnabled, true);
  assert.equal(worker.fetchCount, 1);
  assert.ok(worker.lastRequest.capture_id);
});


test("stop removes alarm and later alarm event does not capture again", async () => {
  const worker = createWorker();
  await worker.send({ type: "start-auto-capture", intervalSeconds: 300 });
  const countWhenStopped = worker.fetchCount;

  const stopped = await worker.send({ type: "stop-auto-capture" });
  await worker.fireAlarm();

  assert.equal(stopped.running, false);
  assert.equal(worker.alarms.has(alarmName), false);
  assert.equal(worker.storage.autoCaptureEnabled, false);
  assert.equal(worker.fetchCount, countWhenStopped);
});


test("manual capture remains available through the same content-script flow", async () => {
  const worker = createWorker();
  const result = await worker.send({ type: "manual-capture" });

  assert.equal(result.ok, true);
  assert.equal(worker.pageMessageCount, 1);
  assert.equal(worker.fetchCount, 1);
  assert.equal(worker.storage.lastResult, "success");
  assert.equal(worker.storage.records, 118);
});


test("wrong FUTBIN page records an error and sends no HTML to the backend", async () => {
  const worker = createWorker("https://www.futbin.com/27/player/506/example");
  const result = await worker.send({ type: "manual-capture" });

  assert.equal(result.ok, false);
  assert.match(result.message, /Wrong page/);
  assert.equal(worker.pageMessageCount, 0);
  assert.equal(worker.fetchCount, 0);
  assert.equal(worker.storage.lastResult, "error");
});


test("alarm captures only while auto mode remains enabled", async () => {
  const worker = createWorker();
  await worker.send({ type: "start-auto-capture", intervalSeconds: 60 });
  await worker.fireAlarm();

  assert.equal(worker.fetchCount, 2);
  assert.equal(worker.alarms.get(alarmName).periodInMinutes, 1);
});


test("content script captures the current DOM and refuses a different page", () => {
  let listener;
  let response;
  const chrome = { runtime: { onMessage: { addListener: (callback) => { listener = callback; } } } };
  const document = {
    title: "Fixture title",
    documentElement: { outerHTML: "<html>current loaded DOM</html>" },
  };
  runInNewContext(contentSource, {
    chrome,
    document,
    window: { location: { href: "https://www.futbin.com/27/market-player-list?sort=pc" } },
    crypto: { randomUUID },
    Date,
  });
  listener({ type: "capture-current-dom" }, {}, (value) => { response = value; });
  assert.equal(response.ok, true);
  assert.equal(response.payload.html, "<html>current loaded DOM</html>");
  assert.equal(response.payload.title, "Fixture title");
  assert.ok(response.payload.capture_id);

  response = undefined;
  const wrongChrome = { runtime: { onMessage: { addListener: (callback) => { listener = callback; } } } };
  runInNewContext(contentSource, {
    chrome: wrongChrome,
    document,
    window: { location: { href: "https://www.futbin.com/27/player/506/example" } },
    crypto: { randomUUID },
    Date,
  });
  listener({ type: "capture-current-dom" }, {}, (value) => { response = value; });
  assert.equal(response.ok, false);
  assert.equal(response.code, "invalid_page");
});
