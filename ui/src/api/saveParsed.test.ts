import assert from "node:assert/strict";
import { test } from "node:test";
import { saveOnce, saveParsed } from "./saveParsed";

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

test("an entry that is being saved is not saved again", async () => {
  const saving = new Set<string>();
  const saved: string[] = [];
  let finish = () => {};
  const slowly = async (entries: string[]) => {
    saved.push(...entries);
    await new Promise<void>((resolve) => { finish = resolve; });
    return true;
  };

  const first = saveOnce(["a", "b"], saving, slowly);
  assert.equal(await saveOnce(["a", "b"], saving, slowly), false);
  assert.deepEqual(saved, ["a", "b"]);

  finish();
  assert.equal(await first, true);
  assert.equal(saving.size, 0);
});

test("all entries are only done when none was left to an earlier click", async () => {
  const saving = new Set(["a"]);
  const saved: string[] = [];
  const done = await saveOnce(["a", "b"], saving, async (entries) => { saved.push(...entries); return true; });

  assert.deepEqual(saved, ["b"]);
  assert.equal(done, false);
});

test("an entry can be saved again after its save failed", async () => {
  const saving = new Set<string>();
  await assert.rejects(saveOnce(["a"], saving, async () => { throw new Error("no connection"); }));

  assert.equal(await saveOnce(["a"], saving, async () => true), true);
});
