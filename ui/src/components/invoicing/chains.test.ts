import assert from "node:assert/strict";
import { test } from "node:test";
import { buildChains } from "./chains";
import type { Entity } from "../../api/types";

function doc(id: number, fields: Record<string, unknown> = {}): Entity {
  return { id, date: "2026-01-01", contract_id: 1, project_id: 1, ...fields };
}

function reminder(id: number, headId: number, level = 1): Entity {
  return doc(id, { document_type: "reminder", reminder_chain_head_id: headId, reminder_level: level });
}

test("a reminder of an unlinked deposit is listed under the deposit chain", () => {
  const deposit = doc(1, { document_type: "deposit" });
  const rem = reminder(2, 1);
  const chains = buildChains([deposit, rem]);

  assert.equal(chains.length, 1);
  assert.equal(chains[0].root.id, 1);
  assert.deepEqual(chains[0].reminders.map((r) => r.id), [2]);
});

test("a reminder of a deposit settled by a final invoice stays in the final's chain", () => {
  const deposit = doc(1, { document_type: "deposit", deposit_for_id: 3 });
  const rem = reminder(2, 1);
  const final = doc(3, { document_type: "final", deposit_chain_head_id: 3 });
  const chains = buildChains([deposit, rem, final]);

  assert.equal(chains.length, 1);
  assert.equal(chains[0].root.id, 3);
  assert.deepEqual(chains[0].deposits.map((d) => d.id), [1]);
  assert.deepEqual(chains[0].reminders.map((r) => r.id), [2]);
});
