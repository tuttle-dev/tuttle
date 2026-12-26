import { useState } from "react";
import { Pencil, Plus, X } from "lucide-react";
import { rpc } from "../../api/rpc";
import { formatAmount, formatDate, formatMoney, localDateIso } from "../../api/entity";
import { Dialog, DialogHeader, DialogBody, DialogFooter } from "../shared/Dialog";

interface Payment { due_date: string; amount: number; assumed: boolean }

/** A date the tax data gives for a prepayment. `suggested` is its share of the estimated tax. */
interface Instalment { due_date: string; share: number; suggested: number | null }

interface Schedule { label: string; instalments: Instalment[] }

export interface PrepaymentYear {
  tax_year: number;
  /** Of all its amounts: as entered, else the country's. */
  currency: string;
  payments: Payment[];
  /** Whether the payments repeat an earlier year's, for lack of a notice. */
  assumed: boolean;
  total: number;
  schedules: Schedule[];
}

export interface Prepayments {
  years: PrepaymentYear[];
  /** Amounts left out for lack of an exchange rate, one line each. */
  unconverted: string[];
}

/** Whether there is anything to show or enter: not for a country without tax data. */
export function hasPrepayments(data: Prepayments | null): data is Prepayments {
  return !!data && data.years.some((y) => y.payments.length > 0 || y.schedules.length > 0);
}

/** The income tax prepayments of each tax year, with a dialog to enter them. `onSaved` loads *data* again. */
export function PrepaymentYears({ data, onSaved }: { data: Prepayments; onSaved: () => Promise<void> }) {
  const [editing, setEditing] = useState<PrepaymentYear | null>(null);
  const today = localDateIso(new Date());

  return (
    <div className="space-y-4">
      {data.years.map((year) => {
        const empty = year.payments.length === 0;
        return (
          <div key={year.tax_year}>
            <div className="flex items-center gap-2 pb-1.5 border-b border-border-subtle">
              <span className="text-sm font-semibold">{year.tax_year}</span>
              {year.assumed && (
                <span title="No amounts entered for this year yet, so the last one is carried on"
                  className="text-[11px] font-medium px-1.5 rounded bg-bg-hover text-tertiary">
                  Assumed
                </span>
              )}
              <button onClick={() => setEditing(year)} aria-label={`${empty ? "Add" : "Edit"} prepayments for ${year.tax_year}`}
                className="ml-auto flex items-center gap-1 px-2 py-0.5 rounded-md text-xs text-secondary hover:text-primary hover:bg-bg-hover transition-colors">
                {empty ? <Plus size={12} /> : <Pencil size={11} />} {empty ? "Add" : "Edit"}
              </button>
            </div>
            {!empty && (
              <div className={`text-sm ${year.assumed ? "text-tertiary" : ""}`}>
                {year.payments.map((p, i) => (
                  <div key={i} className={`flex justify-between py-1.5 border-b border-border-subtle/50 ${p.due_date < today ? "text-muted" : ""}`}>
                    <span>{formatDate(p.due_date)}</span>
                    <span className="tabular-nums">{formatMoney(p.amount, year.currency)}</span>
                  </div>
                ))}
                <div className="flex justify-between pt-1.5 font-semibold">
                  <span>Total</span>
                  <span className="tabular-nums">{formatMoney(year.total, year.currency)}</span>
                </div>
              </div>
            )}
          </div>
        );
      })}
      {editing && (
        <PrepaymentsDialog year={editing} onClose={() => setEditing(null)}
          onSaved={async () => { await onSaved(); setEditing(null); }} />
      )}
    </div>
  );
}

/** One line of the dialog. A row the user has not typed in follows the amount above it. */
interface Row {
  key: number;
  due: string;
  amount: string;
  /** Of the year's tax, and what that comes to by the estimate; null for a payment that is not on the schedule. */
  share: number | null;
  suggested: number | null;
  hint: number | null;
  typed: boolean;
}

let nextKey = 0;

/** Rows for the dates of *schedule*, still without amounts; what is assumed or suggested shows as a hint. */
function scheduleRows(schedule: Schedule | undefined, assumed: Payment[]): Row[] {
  return (schedule?.instalments ?? []).map((i) => ({
    key: nextKey++,
    due: i.due_date,
    amount: "",
    share: i.share,
    suggested: i.suggested,
    hint: assumed.find((p) => p.due_date === i.due_date)?.amount ?? i.suggested,
    typed: false,
  }));
}

/** The rows the dialog opens with: the amounts entered for the year, else the usual due dates. */
function initialRows(year: PrepaymentYear, schedule: Schedule | undefined): Row[] {
  if (year.assumed || year.payments.length === 0) return scheduleRows(schedule, year.payments);
  const usual = schedule?.instalments ?? [];
  return year.payments.map((p, i) => {
    const instalment = usual.length === year.payments.length ? usual[i] : usual.find((u) => u.due_date === p.due_date);
    return {
      key: nextKey++, due: p.due_date, amount: String(p.amount),
      share: instalment?.share ?? null, suggested: instalment?.suggested ?? null, hint: null, typed: true,
    };
  });
}

/** The schedule the year's payments follow, else the country's usual one. */
function initialSchedule(year: PrepaymentYear): Schedule | undefined {
  return year.schedules.find((s) => s.instalments.length === year.payments.length) ?? year.schedules[0];
}

const INPUT = "w-full px-3 py-1.5 rounded-md bg-bg-card border border-border-subtle text-sm text-primary outline-none focus:border-accent transition-colors placeholder:text-muted";

/** Enter a year's prepayments as the notice lists them: a date and an amount each. */
function PrepaymentsDialog({ year, onClose, onSaved }: {
  year: PrepaymentYear; onClose: () => void; onSaved: () => Promise<void>;
}) {
  const { currency } = year;
  const [schedule, setSchedule] = useState(() => initialSchedule(year));
  const [rows, setRows] = useState<Row[]>(() => initialRows(year, schedule));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const suggestions = schedule?.instalments.filter((i) => i.suggested != null) ?? [];
  // Hints are not amounts: without any amount, there is only something to save once every payment of the year was cleared.
  const cleared = !year.assumed && year.payments.length > 0 && rows.every((r) => r.typed);
  const canSave = cleared || rows.some((r) => r.amount.trim() !== "");
  const total = rows.reduce((sum, r) => sum + (parseFloat(r.amount) || 0), 0);

  function choose(next: Schedule) {
    setSchedule(next);
    setRows(next === initialSchedule(year) ? initialRows(year, next) : scheduleRows(next, []));
  }

  function patch(key: number, change: Partial<Row>) {
    setRows((current) => current.map((r) => (r.key === key ? { ...r, ...change } : r)));
  }

  /** Set one amount, and carry it on, by share, to the rows below up to the next one typed in. */
  function type(index: number, text: string) {
    setRows((current) => {
      const from = current[index];
      const value = parseFloat(text);
      const next = current.findIndex((r, i) => i > index && r.typed);
      return current.map((r, i) => {
        if (i === index) return { ...r, amount: text, typed: true };
        if (i < index || (next !== -1 && i >= next)) return r;
        if (Number.isNaN(value)) return { ...r, amount: "" };
        const ratio = from.share && r.share ? r.share / from.share : 1;
        return { ...r, amount: String(Math.round(value * ratio * 100) / 100) };
      });
    });
  }

  /** Set the estimated amounts, keeping the dates; only without any row of the schedule left does it start over. */
  function fillEstimate() {
    setRows((current) => (current.some((r) => r.suggested != null) ? current : scheduleRows(schedule, [])).map((r) =>
      r.suggested == null ? r : { ...r, amount: String(r.suggested), typed: true }));
  }

  function addRow() {
    setRows((current) => [...current, { key: nextKey++, due: "", amount: "", share: null, suggested: null, hint: null, typed: true }]);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    const payments = rows
      .filter((r) => r.amount.trim() !== "")
      .map((r) => ({ due_date: r.due, amount: parseFloat(r.amount) }));
    const res = await rpc("tax.save_prepayments", { tax_year: year.tax_year, payments, currency });
    if (res.ok) await onSaved();
    else setError(res.error || "Failed to save tax prepayments.");
    setSaving(false);
  }

  return (
    <Dialog onClose={onClose} dismissible={!saving} width="w-[420px]" labelledBy="prepayments-title">
      <form onSubmit={submit} className="contents">
        <DialogHeader className="flex items-center justify-between gap-3">
          <h2 id="prepayments-title" className="text-base font-semibold">Tax Prepayments {year.tax_year}</h2>
          {year.schedules.length > 1 && (
            <div className="inline-flex rounded-md overflow-hidden border border-border">
              {year.schedules.map((s, i) => (
                <button key={s.label} type="button" onClick={() => choose(s)} aria-pressed={s === schedule}
                  className={`px-2.5 h-7 text-xs transition-colors ${i > 0 ? "border-l border-border" : ""} ${
                    s === schedule ? "bg-bg-selected text-primary font-medium" : "text-tertiary hover:text-secondary"
                  }`}>
                  {s.label}
                </button>
              ))}
            </div>
          )}
        </DialogHeader>
        <DialogBody className="px-5 py-4 space-y-2">
          <div className="grid grid-cols-[1fr_1fr_1.75rem] gap-2 text-[10px] font-semibold text-muted uppercase">
            <span>Due</span><span>Amount ({currency})</span>
          </div>
          {rows.map((row, i) => (
            <div key={row.key} className="grid grid-cols-[1fr_1fr_1.75rem] gap-2 items-center">
              <input type="date" aria-label={`Due date ${i + 1}`} max="9999-12-31" value={row.due}
                required={row.amount.trim() !== ""} onChange={(e) => patch(row.key, { due: e.target.value })} className={INPUT} />
              <input type="number" aria-label={`Amount ${i + 1}`} min="0" step="0.01" value={row.amount} autoFocus={i === 0}
                placeholder={row.hint == null ? "0" : String(row.hint)} onChange={(e) => type(i, e.target.value)}
                className={`${INPUT} tabular-nums`} />
              <button type="button" aria-label={`Remove payment ${i + 1}`} title="Remove"
                onClick={() => setRows((current) => current.filter((r) => r.key !== row.key))}
                className="h-7 w-7 flex items-center justify-center rounded-md text-tertiary hover:text-status-danger hover:bg-status-danger/10 transition-colors">
                <X size={14} />
              </button>
            </div>
          ))}
          <div className="flex items-center justify-between pt-1">
            <button type="button" onClick={addRow}
              className="flex items-center gap-1 px-2 py-1 -ml-2 rounded-md text-xs text-secondary hover:text-primary hover:bg-bg-hover transition-colors">
              <Plus size={12} /> Add Payment
            </button>
            <span className="text-sm text-secondary mr-9">
              Total <span className="font-semibold text-primary tabular-nums">{formatMoney(total, currency)}</span>
            </span>
          </div>
          {error && <p className="text-xs text-status-danger">{error}</p>}
        </DialogBody>
        <DialogFooter className="flex items-center gap-2">
          {suggestions.length > 0 && (
            <button type="button" onClick={fillEstimate}
              title={`Estimated income tax: ${suggestions.map((i) => formatAmount(i.suggested ?? 0, currency)).join(", ")}`}
              className="px-3 py-1.5 -ml-3 rounded-md text-sm text-secondary hover:text-primary hover:bg-bg-hover transition-colors">
              Use Estimate
            </button>
          )}
          <button type="button" onClick={onClose}
            className="ml-auto px-4 py-1.5 rounded-md text-sm text-secondary hover:text-primary hover:bg-bg-hover transition-colors">
            Cancel
          </button>
          <button type="submit" disabled={saving || !canSave}
            className="px-4 py-1.5 rounded-md text-sm font-medium bg-accent text-on-fill hover:bg-accent/90 transition-colors disabled:opacity-50">
            {saving ? "Saving…" : "Save"}
          </button>
        </DialogFooter>
      </form>
    </Dialog>
  );
}
