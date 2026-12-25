import assert from "node:assert/strict";
import { test } from "node:test";
import { saveParsed } from "./saveParsed";

const nameOf = (entry: { name: string }) => entry.name;

test("entries that can't be saved are returned, with the reason of the first", async () => {
  const [a, b, c, d] = ["a", "b", "c", "d"].map((name) => ({ name }));
  const saved: string[] = [];
  const { failed, error } = await saveParsed([a, b, c, d], async (entry) => {
    if (entry === b) return { ok: false, error: "Contract is required." };
    if (entry === c) return { ok: false, error: "Another reason." };
    saved.push(entry.name);
    return { ok: true, error: null };
  }, nameOf);

  assert.deepEqual(saved, ["a", "d"]);
  assert.deepEqual(failed, [b, c]);
  assert.equal(error, "b: Contract is required.");
});

test("nothing is left over when every entry is saved", async () => {
  const result = await saveParsed([{ name: "a" }], async () => ({ ok: true, error: null }), nameOf);

  assert.deepEqual(result, { failed: [], error: null });
});

test("a failure without a reason still gives a message", async () => {
  const { error } = await saveParsed([{ name: "a" }], async () => ({ ok: false, error: null }), nameOf);

  assert.equal(error, "a: Could not be saved.");
});
