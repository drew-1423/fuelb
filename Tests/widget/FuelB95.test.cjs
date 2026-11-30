const assert = require("node:assert/strict");
const fs = require("node:fs");
const {test} = require("node:test");
const vm = require("node:vm");

const code = fs.readFileSync(new URL("../../scripts/FuelB95.js", "file://" + __filename), "utf8");
const now = Date.parse("2026-11-30T12:00:00Z");
const seconds = now / 1000;
const every = 6 * 60 * 60 * 1000;

async function run({saved, checked = now - every, remote, unavailable = false}) {
    let lines = [], requests = 0, written, widget;
    class Widget {
        setPadding() {}
        addSpacer() {}
        addText(value) {
            lines.push(value);
            return {};
        }
    }
    class Clock extends Date {
        static now() { return now; }
    }
    class Color {
        static white() { return new Color(); }
    }
    class Request {
        constructor() { requests++; }
        async loadJSON() {
            if (unavailable) throw Error("unavailable");
            return remote;
        }
    }
    const FileManager = {local: () => ({
        joinPath: () => "cache",
        libraryDirectory: () => "",
        fileExists: () => saved !== undefined,
        readString: () => saved,
        modificationDate: () => new Date(checked),
        writeString: (_, value) => { written = JSON.parse(value); }
    })};
    const Script = {setWidget: value => { widget = value; }, complete() {}};
    await vm.runInNewContext("(async () => {" + code + "})()", {
        FileManager, Script, Color, Request, Date: Clock, ListWidget: Widget,
        Font: {boldSystemFont() {}, mediumSystemFont() {}}, config: {runsInWidget: true}
    });
    return {lines, requests, written, refreshAt: widget.refreshAfterDate.getTime()};
}

test("warm cache shows the exact absolute and percentage deltas without a request", async () => {
    const result = await run({saved: JSON.stringify([2158000, 2110706, seconds - 60]), checked: now});
    assert.equal(result.requests, 0);
    assert.equal(result.refreshAt, now + every);
    assert.ok(result.lines.includes("NEXT UPDATE · RESEARCH ESTIMATE"));
    assert.ok(result.lines.includes("▼ -47,294 LBP (-2.19%)"));
});

test("offline cache retains a visible stale warning", async () => {
    const result = await run({saved: JSON.stringify([2158000, 2110706, seconds - 86400]), unavailable: true});
    assert.equal(result.requests, 1);
    assert.equal(result.refreshAt, now + every);
    assert.ok(result.lines.includes("OFFLINE • STALE DATA"));
    assert.equal(result.written, undefined);
});

test("invalid local JSON and invalid future remote feed show no data", async () => {
    const result = await run({saved: "{", remote: [2158000, 2110706, seconds + 7200]});
    assert.equal(result.requests, 1);
    assert.ok(result.lines.includes("OFFLINE • NO SAVED DATA"));
    assert.ok(result.lines.includes("Price unavailable"));
    assert.equal(result.written, undefined);
});

test("older remote results cannot overwrite a newer saved publication", async () => {
    const result = await run({saved: JSON.stringify([2158000, 2110706, seconds - 60]),
                              remote: [2000000, 2000000, seconds - 90]});
    assert.ok(result.lines.includes("2,158,000 LBP"));
    assert.equal(result.written, undefined);
});

test("the published null forecast replaces a cached estimate", async () => {
    const result = await run({saved: JSON.stringify([2158000, 2110706, seconds - 60]),
                              remote: [2158000, null, seconds]});
    assert.equal(result.requests, 1);
    assert.deepEqual(result.written, [2158000, null, seconds]);
    assert.ok(result.lines.includes("Forecast unavailable"));
});
