/**
 * Helpers for working with generic Entity dicts from Python.
 */

import type { Entity } from "./types";

/** One income-dependent recurring expense, already resolved to an amount.
 * The amount is null when it is charged on taxed income and the tax is unknown. */
export type DynamicLine = { title: string; rate: number; amount: number | null; tax_deductible: boolean };

export function str(e: Entity, key: string): string {
  const v = e[key];
  if (v == null) return "";
  if (typeof v === "string") return v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  return String(v);
}

export function num(e: Entity, key: string): number {
  const v = e[key];
  if (v == null) return 0;
  if (typeof v === "number") return v;
  if (typeof v === "string") return parseFloat(v) || 0;
  return 0;
}

/** A number the core may leave out (null), e.g. a figure that needs a tax estimate. */
export function maybeNum(e: Entity, key: string): number | null {
  return e[key] == null ? null : num(e, key);
}

export function int(e: Entity, key: string): number {
  return Math.round(num(e, key));
}

export function bool(e: Entity, key: string): boolean {
  const v = e[key];
  if (typeof v === "boolean") return v;
  if (typeof v === "number") return v !== 0;
  return false;
}

export function entity(e: Entity, key: string): Entity | null {
  const v = e[key];
  if (v && typeof v === "object" && "id" in v) return v as Entity;
  return null;
}

/** Traverse a dot-separated path through nested entities, e.g. "contract.client.name" */
export function deep(e: Entity, path: string): unknown {
  const parts = path.split(".");
  let cur: unknown = e;
  for (const p of parts) {
    if (cur == null || typeof cur !== "object") return null;
    cur = (cur as Record<string, unknown>)[p];
  }
  return cur;
}

export function deepStr(e: Entity, path: string): string {
  const v = deep(e, path);
  if (v == null) return "";
  return String(v);
}

export function list(e: Entity, key: string): Entity[] {
  const v = e[key];
  if (Array.isArray(v)) return v as Entity[];
  return [];
}

export function fullName(e: Entity): string {
  return [str(e, "first_name"), str(e, "last_name")].filter(Boolean).join(" ");
}

export function displayName(e: Entity): string {
  const name = fullName(e);
  if (name) return name;
  const company = str(e, "company");
  if (company) return company;
  const n = str(e, "name");
  if (n) return n;
  return "—";
}

/** Avatar initials for a contact or client: the first letters of the first
 * two words of its name, or the first two letters of a one-word name. */
export function initials(e: Entity): string {
  const name = fullName(e) || str(e, "company") || str(e, "name");
  const words = name.split(/\s+/).filter(Boolean);
  if (words.length === 0) return "?";
  const letters = words.length === 1 ? words[0].slice(0, 2) : words[0][0] + words[1][0];
  return letters.toUpperCase();
}

/** Today, or *d*, as a local calendar date "YYYY-MM-DD". `toISOString()` gives the UTC date instead. */
export function localDateIso(d: Date = new Date()): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/**
 * A calendar date such as "2026-10-18" as local midnight. `new Date("2026-10-18")`
 * is UTC midnight, which west of UTC is still the day before. Strings with a time pass through.
 */
export function parseLocalDate(iso: string): Date {
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(y, m - 1, d);
  }
  return new Date(iso);
}

export function formatDate(iso: string): string {
  if (!iso) return "";
  try {
    return parseLocalDate(iso).toLocaleDateString("en-US", {
      month: "short",
      day: "numeric",
      year: "numeric",
    });
  } catch {
    return iso;
  }
}

/** Money in the core's en-US currency style ("€3,451.00"), dropping zero cents ("€24,000"). */
export function formatMoney(value: number, currency: string): string {
  const digits = Number.isInteger(value) ? 0 : 2;
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency", currency, minimumFractionDigits: digits, maximumFractionDigits: digits,
    }).format(value);
  } catch {
    return `${value} ${currency}`;
  }
}

/** Money rounded to at most `maxDigits` decimals, whole amounts by default ("€3,451"). */
export function formatAmount(value: number, currency: string, maxDigits = 0): string {
  try {
    return new Intl.NumberFormat("en-US", { style: "currency", currency, maximumFractionDigits: maxDigits }).format(value);
  } catch {
    return `${currency} ${value.toFixed(maxDigits)}`;
  }
}

export function dateRange(e: Entity): string {
  const start = str(e, "start_date");
  const end = str(e, "end_date");
  if (start && end) return `${formatDate(start)} – ${formatDate(end)}`;
  if (start) return `From ${formatDate(start)}`;
  if (end) return `Until ${formatDate(end)}`;
  return "";
}

export function projectStatus(e: Entity): string {
  const stage = str(e, "stage");
  if (stage) return stage;
  const completed = bool(e, "is_completed");
  if (completed) return "Completed";
  // A project past its end date stays Active until the user completes it.
  const start = str(e, "start_date");
  if (start > localDateIso()) return "Upcoming";
  return "Active";
}

export function invoiceStatus(e: Entity): string {
  // The core derives the status (Invoice.status) on the local date: an invoice is
  // overdue from the day after its due date, the same for the app and every figure.
  const status = str(e, "status");
  return status ? status[0].toUpperCase() + status.slice(1) : "Draft";
}

export function isReminder(e: Entity): boolean {
  return bool(e, "is_reminder") || str(e, "document_type") === "reminder";
}

export function isDeposit(e: Entity): boolean {
  return bool(e, "is_deposit") || str(e, "document_type") === "deposit";
}

export function isFinalInvoice(e: Entity): boolean {
  return bool(e, "is_final_invoice") || str(e, "document_type") === "final";
}

export function reminderLevel(e: Entity): number {
  return num(e, "reminder_level");
}

export function reminderChainHeadId(e: Entity): number | null {
  const v = e.reminder_chain_head_id;
  if (v == null) return null;
  return typeof v === "number" ? v : null;
}

export function depositChainHeadId(e: Entity): number | null {
  const v = e.deposit_chain_head_id;
  if (v == null) return null;
  return typeof v === "number" ? v : null;
}

/** Milestone title or first line-item description for a deposit invoice. */
export function depositMilestoneLabel(e: Entity): string {
  const title = deepStr(e, "milestone.title");
  if (title) return title;
  const items = list(e, "items");
  if (items.length > 0) {
    const desc = str(items[0], "description");
    if (desc) return desc;
  }
  return "";
}

export type MilestoneScheduleStatus = {
  /** Milestones in the contract's payment schedule. */
  total: number;
  /** Milestones already billed. */
  invoicedCount: number;
  /** Documents issued for this schedule: the deposits plus the final invoice. */
  issuedCount: number;
  /** How many of those documents are paid. */
  paidCount: number;
  hasFinal: boolean;
  /** Nothing left to bill or collect on this contract. */
  settled: boolean;
};

export function chainDepositInvoices(root: Entity, nestedDeposits: Entity[]): Entity[] {
  const deps = nestedDeposits.filter(isDeposit);
  if (isDeposit(root)) return [root, ...deps];
  return deps;
}

/** Progress of a contract's payment schedule across a grouped invoice chain.
 *
 * Derived from the invoices themselves rather than the milestones' `invoiced`
 * flags: the invoice list is what the view reloads, so a count taken from it
 * cannot go stale against a contract snapshot embedded in an older invoice.
 */
export function milestoneScheduleStatus(
  root: Entity,
  nestedDeposits: Entity[],
): MilestoneScheduleStatus | null {
  const contract = entity(root, "contract");
  if (!contract) return null;
  const total = list(contract, "payment_milestones").length;
  if (total === 0) return null;

  const deposits = chainDepositInvoices(root, nestedDeposits);
  const hasFinal = isFinalInvoice(root);
  // An ordinary invoice on a contract that happens to have a schedule is not
  // part of that schedule, so it must not advertise the schedule's progress.
  if (!hasFinal && deposits.length === 0) return null;
  const issued = hasFinal ? [...deposits, root] : deposits;
  const paidCount = issued.filter((inv) => invoiceStatus(inv) === "Paid").length;

  // A final invoice settles every milestone the deposits did not cover, so its
  // presence means the whole schedule has been billed out.
  const covered = new Set(deposits.map((d) => int(d, "milestone_id")).filter((id) => id > 0));
  const invoicedCount = hasFinal ? total : covered.size;

  const settled = hasFinal
    ? invoiceStatus(root) === "Paid"
    : invoicedCount === total && issued.length > 0 && paidCount === issued.length;

  return { total, invoicedCount, issuedCount: issued.length, paidCount, hasFinal, settled };
}
