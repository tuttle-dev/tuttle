import assert from "node:assert/strict";
import { test } from "node:test";
import type { Entity } from "../../api/types";
import { buildChains } from "./chains";

const document = (id: number, document_type: string, more: Partial<Entity> = {}): Entity => ({
  id, document_type, date: `2026-10-0${id}`, contract_id: 1, project_id: 1,
  is_reminder: document_type === "reminder", is_deposit: document_type === "deposit", is_final_invoice: document_type === "final",
  reminder_chain_head_id: id, ...more,
});
const reminder = (id: number, of: number, reminder_level: number) =>
  document(id, "reminder", { reminder_chain_head_id: of, reminder_level });

const listed = (invoices: Entity[]) =>
  buildChains(invoices).map((c) => [c.root.id, ...c.followers.map((doc) => doc.id)]);

test("an invoice's reminders are listed below it in order", () => {
  assert.deepEqual(listed([reminder(3, 1, 2), reminder(2, 1, 1), document(1, "invoice")]), [[1, 2, 3]]);
});

test("a deposit's reminders are listed below it, before the final invoice's", () => {
  const settled = { deposit_for_id: 5, deposit_chain_head_id: 5 };
  assert.deepEqual(
    listed([
      document(5, "final"), document(1, "deposit", settled), document(3, "deposit", settled),
      reminder(2, 1, 1), reminder(6, 5, 1),
    ]),
    [[5, 1, 2, 3, 6]],
  );
});

test("without a final invoice, each deposit is followed by its own reminders", () => {
  assert.deepEqual(listed([document(1, "deposit"), document(2, "deposit"), reminder(3, 2, 1), reminder(4, 1, 1)]), [[1, 4, 2, 3]]);
});
