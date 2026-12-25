import { str, num, isReminder, isDeposit, isFinalInvoice, depositChainHeadId } from "../../api/entity";
import type { Entity } from "../../api/types";

// followers: what is listed below the root, each deposit followed by its own reminders.
export type InvoiceChain = { root: Entity; reminders: Entity[]; deposits: Entity[]; followers: Entity[] };

function depositGroupKey(inv: Entity): string {
  return `${num(inv, "contract_id")}-${num(inv, "project_id")}`;
}

export function buildChains(invoices: Entity[]): InvoiceChain[] {
  const roots: Entity[] = [];
  const reminders: Entity[] = [];
  const linkedDeposits: Entity[] = [];
  const orphanDeposits: Entity[] = [];
  const finalsByGroup = new Map<string, Entity>();

  for (const inv of invoices) {
    if (isReminder(inv)) {
      reminders.push(inv);
    } else if (isFinalInvoice(inv)) {
      roots.push(inv);
      finalsByGroup.set(depositGroupKey(inv), inv);
    } else if (isDeposit(inv)) {
      if (depositChainHeadId(inv) != null) linkedDeposits.push(inv);
      else orphanDeposits.push(inv);
    } else {
      roots.push(inv);
    }
  }

  const depositMap = new Map<number, Entity[]>();
  for (const root of roots) {
    depositMap.set(root.id, []);
  }

  const remindersOf = (inv: Entity) => reminders
    .filter((rem) => rem.reminder_chain_head_id === inv.id)
    .sort((a, b) => num(a, "reminder_level") - num(b, "reminder_level"));

  for (const dep of linkedDeposits) {
    const headId = depositChainHeadId(dep);
    if (headId != null && depositMap.has(headId)) {
      depositMap.get(headId)!.push(dep);
    } else {
      orphanDeposits.push(dep);
    }
  }

  const orphanByGroup = new Map<string, Entity[]>();
  for (const dep of orphanDeposits) {
    const key = depositGroupKey(dep);
    if (!orphanByGroup.has(key)) orphanByGroup.set(key, []);
    orphanByGroup.get(key)!.push(dep);
  }

  for (const [key, deps] of orphanByGroup) {
    const sorted = [...deps].sort(
      (a, b) => str(a, "date").localeCompare(str(b, "date")) || a.id - b.id,
    );
    const finalInv = finalsByGroup.get(key);
    if (finalInv && depositMap.has(finalInv.id)) {
      depositMap.get(finalInv.id)!.push(...sorted);
      continue;
    }
    const [head, ...rest] = sorted;
    roots.push(head);
    depositMap.set(head.id, rest);
  }

  return roots.map((root) => {
    const rems = remindersOf(root);
    const deps = (depositMap.get(root.id) || []).sort(
      (a, b) => str(a, "date").localeCompare(str(b, "date")) || a.id - b.id,
    );
    const below = deps.flatMap((dep) => [dep, ...remindersOf(dep)]);
    // A deposit that heads its group is followed by its own reminders first, or they'd seem to be another's.
    const followers = isDeposit(root) ? [...rems, ...below] : [...below, ...rems];
    return { root, reminders: rems, deposits: deps, followers };
  });
}
