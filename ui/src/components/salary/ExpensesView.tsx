import { useEffect, useState, useRef } from "react";
import { ReceiptText, Plus, Percent } from "lucide-react";
import { rpc } from "../../api/rpc";
import { str, num, formatAmount, formatDate, dateRange } from "../../api/entity";
import { Toolbar, ToolbarButtonPrimary, ListDetailLayout, LIST_ROW_PADDING } from "../shared/ToolbarButtons";
import { EmptyStateIntro } from "../shared/EmptyStateIntro";
import { DetailHeader, DetailAction, DetailDeleteAction, DetailSubmit, DETAIL_PANE } from "../shared/DetailHeader";
import { DetailFields, DetailField } from "../shared/DetailFields";
import { StatusBadge } from "../shared/StatusBadge";
import { LoadError, LoadingState } from "../shared/LoadStates";
import { useFieldRequirements } from "../../hooks/useFieldRequirements";
import { useAutoSelect } from "../../hooks/useAutoSelect";
import type { Entity } from "../../api/types";

type Mode = "view" | "edit" | "create";

const CYCLE_OPTIONS = [
  { value: "hourly", label: "Hourly" },
  { value: "daily", label: "Daily" },
  { value: "weekly", label: "Weekly" },
  { value: "monthly", label: "Monthly" },
  { value: "quarterly", label: "Quarterly" },
  { value: "yearly", label: "Yearly" },
];

const CATEGORY_OPTIONS = [
  { value: "operating", label: "Operating" },
  { value: "insurance", label: "Insurance" },
  { value: "health", label: "Health Care" },
  { value: "pension", label: "Pension" },
  { value: "professional", label: "Professional" },
  { value: "other", label: "Other" },
];

/** A dynamic expense is a percentage of income; `rate` is what distinguishes it. */
function isDynamic(expense: Entity): boolean {
  return expense.rate != null;
}

/** The core derives the status (`RecurringExpense.status`) from the start and end date. */
function isActive(expense: Entity): boolean {
  return str(expense, "status") === "Active";
}

/** The date that matters next for the list row: when it starts, else when it ends. */
function nextDate(expense: Entity): string {
  if (str(expense, "status") === "Upcoming") return `from ${formatDate(str(expense, "start_date"))}`;
  const end = str(expense, "end_date");
  return end ? `until ${formatDate(end)}` : "";
}

function fmtRate(rate: number): string {
  return `${rate}% of income`;
}

/** A dynamic expense has no recurrence, so `period` carries the basis of its min/max. */
const BOUNDS_BASIS_OPTIONS = [
  { value: "yearly", label: "Per year" },
  { value: "monthly", label: "Per month" },
];

function basisSuffix(period: string): string {
  return period === "yearly" ? "/yr" : "/mo";
}

/** How many months one period spans (mirrors backend `PERIOD_TO_MONTHS`). */
const PERIOD_TO_MONTHLY_DIVISOR: Record<string, number> = {
  monthly: 1,
  quarterly: 3,
  yearly: 12,
  weekly: 12 / 52,
  daily: 12 / 365,
  hourly: 1 / 160,
};

function toMonthly(amount: number, period: string): number {
  const divisor = PERIOD_TO_MONTHLY_DIVISOR[period] ?? 1;
  return amount / divisor;
}

export function ExpensesView() {
  const [expenses, setExpenses] = useState<Entity[]>([]);
  const [selected, setSelected] = useState<Entity | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [search, setSearch] = useState("");
  const [mode, setMode] = useState<Mode>("view");
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const selectedIdRef = useRef<number | null>(null);

  useEffect(() => { selectedIdRef.current = selected?.id ?? null; }, [selected]);
  useEffect(() => { load(); }, []);

  async function load(selectId?: number) {
    setLoading(true);
    setLoadFailed(false);
    const res = await rpc<Entity[]>("salary.get_expenses");
    setLoadFailed(!res.ok);
    if (res.ok && res.data) {
      setExpenses(res.data);
      const currentId = selectId ?? selectedIdRef.current;
      if (currentId != null) {
        const updated = res.data.find((e) => e.id === currentId);
        setSelected(updated || null);
      }
    }
    setLoading(false);
  }

  function startCreate() {
    setSelected(null);
    setMode("create");
    setDeleteError(null);
    setSaveError(null);
  }

  function selectExpense(e: Entity) {
    setSelected(e);
    setMode("view");
    setDeleteError(null);
    setSaveError(null);
  }

  function cancelEdit() {
    setMode("view");
    setSaveError(null);
  }

  async function handleSave(data: ExpenseFormData) {
    setSaveError(null);
    const expense: Record<string, unknown> = {
      title: data.title,
      amount: data.amount,
      currency: data.currency,
      period: data.period,
      category: data.category,
      rate: data.rate,
      tax_deductible: data.taxDeductible,
      min_base: data.minBase,
      max_base: data.maxBase,
      start_date: data.startDate,
      end_date: data.endDate,
    };
    if (mode === "edit" && selected) {
      expense.id = selected.id;
    }
    const res = await rpc<Entity>("salary.save_expense", expense);
    if (res.ok) {
      setSaveError(null);
      setMode("view");
      await load(res.data?.id);
    } else {
      setSaveError(res.error || "Failed to save recurring expense.");
    }
  }

  async function handleDelete(id: number) {
    setDeleteError(null);
    const res = await rpc("salary.delete_expense", { expense_id: id });
    if (res.ok) {
      setMode("view");
      await load();
    } else {
      setDeleteError(res.error || "Failed to delete recurring expense.");
    }
  }

  const sorted = [...expenses].sort((a, b) => {
    const aTitle = str(a, "title") || "";
    const bTitle = str(b, "title") || "";
    return aTitle.localeCompare(bTitle);
  });

  const filtered = sorted.filter((e) => {
    if (!search) return true;
    const q = search.toLowerCase();
    const title = str(e, "title").toLowerCase();
    const category = str(e, "category").toLowerCase();
    return title.includes(q) || category.includes(q);
  });

  // Group filtered expenses by category
  const grouped = new Map<string, Entity[]>();
  for (const e of filtered) {
    const cat = str(e, "category") || "other";
    const label = cat.charAt(0).toUpperCase() + cat.slice(1);
    if (!grouped.has(label)) grouped.set(label, []);
    grouped.get(label)!.push(e);
  }

  useAutoSelect(expenses, Array.from(grouped.values()).flat(), selected, setSelected, { enabled: mode === "view" });

  // Monthly total of the fixed expenses charged today, one per currency. Dynamic ones
  // depend on income the backend knows about, so they are only counted, not summed, here.
  const active = expenses.filter(isActive);
  const monthlyTotals = new Map<string, number>();
  for (const e of active) {
    if (isDynamic(e)) continue;
    const cur = str(e, "currency") || "EUR";
    monthlyTotals.set(cur, (monthlyTotals.get(cur) ?? 0) + toMonthly(num(e, "amount"), str(e, "period")));
  }
  const dynamicCount = active.filter(isDynamic).length;

  return (
    <div className="flex flex-col h-full">
      <Toolbar
        title="Expenses"
        actions={<ToolbarButtonPrimary icon={<Plus size={13} />} label="New" onClick={startCreate} />}
        search={{ value: search, onChange: setSearch }}
      />

      {loadFailed && mode === "view" ? (
        <LoadError what="expenses" onRetry={load} />
      ) : loading && expenses.length === 0 ? (
        <LoadingState />
      ) : expenses.length === 0 && mode === "view" ? (
        <EmptyStateIntro
          icon={ReceiptText}
          description="Track your recurring business and personal expenses (e.g. health insurance, software) to accurately calculate your effective freelancer take-home salary."
        />
      ) : (
        <ListDetailLayout
          footer={
            <>
              {filtered.length} recurring expense{filtered.length !== 1 ? "s" : ""}
              {active.length > 0 && (
                <span className="ml-2 text-tertiary">
                  · {[
                    ...Array.from(monthlyTotals, ([cur, total]) => `${formatAmount(total, cur, 2)}/mo`),
                    ...(dynamicCount > 0 ? [`${dynamicCount} income-dependent`] : []),
                  ].join(" + ")}
                </span>
              )}
            </>
          }
          list={
            filtered.length === 0 ? (
              <div className="p-4 text-sm text-center text-tertiary">No matches.</div>
            ) : (
              Array.from(grouped.entries()).map(([category, items]) => (
                <div key={category}>
                  <div className="px-3 py-1.5 text-[10px] font-semibold uppercase tracking-wider text-tertiary bg-bg-sidebar sticky top-0 z-[1]">
                    {category}
                  </div>
                  {items.map((e) => (
                    <ExpenseRow
                      key={e.id}
                      expense={e}
                      isSelected={selected?.id === e.id && mode !== "create"}
                      onSelect={() => selectExpense(e)}
                    />
                  ))}
                </div>
              ))
            )
          }
          detail={
            mode === "create" ? (
              <ExpenseForm onSave={handleSave} onCancel={cancelEdit} error={saveError} />
            ) : mode === "edit" && selected ? (
              <ExpenseForm expense={selected} onSave={handleSave} onCancel={cancelEdit} error={saveError} />
            ) : selected ? (
              <ExpenseDetail
                expense={selected}
                onEdit={() => setMode("edit")}
                onDelete={() => handleDelete(selected.id)}
                deleteError={deleteError}
              />
            ) : (
              <div className="flex flex-col items-center justify-center h-full gap-2 text-tertiary">
                <ReceiptText size={36} strokeWidth={1.2} />
                <span className="text-sm">Select an expense</span>
              </div>
            )
          }
        />
      )}
    </div>
  );
}

/* ---------- List row ---------- */

function ExpenseRow({ expense, isSelected, onSelect }: {
  expense: Entity; isSelected: boolean; onSelect: () => void;
}) {
  const title = str(expense, "title");
  const amount = num(expense, "amount");
  const currency = str(expense, "currency");
  const period = str(expense, "period");
  const dynamic = isDynamic(expense);
  const cost = dynamic ? fmtRate(num(expense, "rate")) : `${formatAmount(amount, currency, 2)} / ${period}`;

  return (
    <button onClick={onSelect}
      className={`w-full text-left ${LIST_ROW_PADDING} border-b border-border-subtle transition-colors flex items-center gap-3
        ${isSelected ? "bg-bg-selected" : "hover:bg-bg-hover"}`}>
      <div className="w-9 h-9 rounded-full bg-bg-card flex items-center justify-center text-sm font-semibold text-secondary shrink-0">
        {dynamic ? <Percent size={16} /> : <ReceiptText size={16} />}
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-2">
          <div className="text-sm font-medium truncate">{title}</div>
          {!isActive(expense) && <StatusBadge status={str(expense, "status")} />}
        </div>
        <div className="text-xs text-tertiary truncate">
          {[cost, nextDate(expense)].filter(Boolean).join(" · ")}
        </div>
      </div>
    </button>
  );
}

/* ---------- Detail view ---------- */

function ExpenseDetail({ expense, onEdit, onDelete, deleteError }: {
  expense: Entity; onEdit: () => void; onDelete: () => void; deleteError: string | null;
}) {
  const title = str(expense, "title");
  const amount = num(expense, "amount");
  const currency = str(expense, "currency");
  const period = str(expense, "period");
  const category = str(expense, "category");
  const monthly = toMonthly(amount, period);
  const dynamic = isDynamic(expense);
  const rate = num(expense, "rate");
  const deductible = expense.tax_deductible === true;
  const minBase = expense.min_base != null ? num(expense, "min_base") : null;
  const maxBase = expense.max_base != null ? num(expense, "max_base") : null;
  const dates = dateRange(expense);

  return (
    <div className={`${DETAIL_PANE} space-y-6`}>
      <DetailHeader title={title}
        badges={
          <>
            <span className="inline-block text-xs font-medium px-2 py-0.5 rounded bg-accent/15 text-accent capitalize">
              {category}
            </span>
            {!isActive(expense) && <StatusBadge status={str(expense, "status")} />}
          </>
        }
        actions={<>
          <DetailAction label="Edit" onClick={onEdit} />
          <DetailDeleteAction key={expense.id} label="Delete expense" onDelete={onDelete} />
        </>} />

      {deleteError && (
        <div className="p-3 rounded-lg bg-status-danger/10 border border-status-danger/30 text-sm text-status-danger">{deleteError}</div>
      )}

      <DetailFields>
        {dynamic ? (
          <DetailField label="Rate">{fmtRate(rate)}</DetailField>
        ) : (
          <>
            <DetailField label="Amount">{formatAmount(amount, currency, 2)}</DetailField>
            <DetailField label="Period">{period.charAt(0).toUpperCase() + period.slice(1)}</DetailField>
          </>
        )}
        {dates && <DetailField label="Dates">{dates}</DetailField>}
        <DetailField label="Tax Treatment">{deductible ? "Deductible" : "Not deductible"}</DetailField>
        <DetailField label={dynamic ? "Monthly Amount" : "Monthly Equivalent"}>
          {dynamic
            ? `${rate}% of ${deductible ? "your taxable profit" : "what is left after tax"}`
            : `${formatAmount(monthly, currency, 2)}/mo`}
          {dynamic && (minBase != null || maxBase != null) && (
            <div className="text-xs text-tertiary mt-1">
              {minBase != null && `charged on at least ${formatAmount(minBase, currency, 2)}${basisSuffix(period)}`}
              {minBase != null && maxBase != null && ", "}
              {maxBase != null && (
                <>
                  {minBase == null && "charged on "}
                  {`income up to ${formatAmount(maxBase, currency, 2)}${basisSuffix(period)}`}
                  {` — at most ${formatAmount((maxBase * rate) / 100, currency, 2)}${basisSuffix(period)}`}
                </>
              )}
            </div>
          )}
        </DetailField>
      </DetailFields>
    </div>
  );
}

/* ---------- Form ---------- */

interface ExpenseFormData {
  title: string;
  amount: number;
  currency: string;
  period: string;
  category: string;
  rate: number | null;
  taxDeductible: boolean;
  minBase: number | null;
  maxBase: number | null;
  startDate: string | null;
  endDate: string | null;
}

/** Optional numeric input -> number, or null when left blank. */
function optionalNum(value: string): number | null {
  const parsed = parseFloat(value);
  return value.trim() === "" || Number.isNaN(parsed) ? null : parsed;
}

/** An income bound of 0 means unbounded, and is stored as null so the clamp is skipped. */
function boundOrNull(value: string): number | null {
  const parsed = optionalNum(value);
  return parsed === 0 ? null : parsed;
}

function ExpenseForm({ expense, onSave, onCancel, error }: {
  expense?: Entity;
  onSave: (data: ExpenseFormData) => void;
  onCancel: () => void;
  error?: string | null;
}) {
  const { isRequired } = useFieldRequirements("salary");
  const [title, setTitle] = useState(expense ? str(expense, "title") : "");
  const [amountStr, setAmountStr] = useState(expense ? str(expense, "amount") : "");
  const [currency, setCurrency] = useState(expense ? str(expense, "currency") : "");
  // A new expense starts in the primary currency; amounts are converted from it.
  useEffect(() => {
    if (expense) return;
    rpc<{ primary: string }>("settings.get_currency").then((res) => {
      const primary = res.ok ? res.data?.primary : undefined;
      setCurrency((current) => current || primary || "EUR");
    });
  }, [expense]);
  const [period, setPeriod] = useState(expense ? str(expense, "period") : "monthly");
  const [category, setCategory] = useState(expense ? str(expense, "category") : "operating");
  const [dynamic, setDynamic] = useState(expense ? isDynamic(expense) : false);
  const [rateStr, setRateStr] = useState(expense && expense.rate != null ? str(expense, "rate") : "");
  const [taxDeductible, setTaxDeductible] = useState(expense ? expense.tax_deductible === true : false);
  const [minStr, setMinStr] = useState(expense && expense.min_base != null ? str(expense, "min_base") : "0");
  const [maxStr, setMaxStr] = useState(expense && expense.max_base != null ? str(expense, "max_base") : "0");
  const [startDate, setStartDate] = useState(expense ? str(expense, "start_date") : "");
  const [endDate, setEndDate] = useState(expense ? str(expense, "end_date") : "");
  const [saving, setSaving] = useState(false);
  const isNew = !expense;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    await onSave({
      title,
      amount: dynamic ? 0 : parseFloat(amountStr) || 0,
      currency,
      period,
      category,
      rate: dynamic ? optionalNum(rateStr) : null,
      taxDeductible,
      minBase: dynamic ? boundOrNull(minStr) : null,
      maxBase: dynamic ? boundOrNull(maxStr) : null,
      startDate: startDate || null,
      endDate: endDate || null,
    });
    setSaving(false);
  }

  const canSave = title.trim() !== "" && (dynamic ? rateStr.trim() !== "" : amountStr.trim() !== "");

  return (
    <form onSubmit={handleSubmit} className={`${DETAIL_PANE} space-y-5`}>
      <DetailHeader title={isNew ? "New Recurring Expense" : "Edit Recurring Expense"}
        actions={<>
          <DetailAction label="Cancel" onClick={onCancel} />
          <DetailSubmit label={saving ? "Saving…" : "Save"} disabled={saving || !canSave} />
        </>} />

      {error && (
        <div className="p-3 rounded-lg bg-status-danger/10 border border-status-danger/30 text-sm text-status-danger">{error}</div>
      )}

      <p className="text-xs text-muted"><span className="text-accent">*</span> Required</p>

      <div className="space-y-4">
        <div>
          <label className="block text-xs text-tertiary mb-1">
            Title{isRequired("title") && <span className="text-accent ml-0.5">*</span>}
          </label>
          <input
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            autoFocus
            required
            placeholder="e.g. Health Insurance"
            className="w-full px-3 py-2 rounded-md text-sm bg-bg-card text-primary border border-border-subtle outline-none focus:border-accent transition-colors placeholder:text-muted"
          />
        </div>

        <div>
          <label className="block text-xs text-tertiary mb-1">Cost</label>
          <div className="flex gap-2">
            {[
              { value: false, label: "Fixed amount", hint: "Same every period" },
              { value: true, label: "Percentage of income", hint: "Health care, pension" },
            ].map((opt) => (
              <button
                key={String(opt.value)}
                type="button"
                onClick={() => {
                  setDynamic(opt.value);
                  // `period` means recurrence for a fixed expense and the min/max
                  // basis for a dynamic one, so the default follows the mode.
                  setPeriod(opt.value ? "yearly" : "monthly");
                }}
                className={`flex-1 px-3 py-2 rounded-md text-left border transition-colors
                  ${dynamic === opt.value ? "border-accent bg-accent/10" : "border-border-subtle hover:bg-bg-hover"}`}
              >
                <div className="text-sm font-medium">{opt.label}</div>
                <div className="text-xs text-tertiary">{opt.hint}</div>
              </button>
            ))}
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3">
          {dynamic ? (
            <div>
              <label className="block text-xs text-tertiary mb-1">
                Rate<span className="text-accent ml-0.5">*</span>
              </label>
              <div className="relative">
                <input
                  type="number"
                  step="0.001"
                  min="0"
                  max="100"
                  value={rateStr}
                  onChange={(e) => setRateStr(e.target.value)}
                  required
                  placeholder="e.g. 19.6"
                  className="w-full px-3 py-2 pr-8 rounded-md text-sm bg-bg-card text-primary border border-border-subtle outline-none focus:border-accent transition-colors placeholder:text-muted"
                />
                <span className="absolute right-3 top-1/2 -translate-y-1/2 text-sm text-tertiary">%</span>
              </div>
            </div>
          ) : (
            <div>
              <label className="block text-xs text-tertiary mb-1">
                Amount{isRequired("amount") && <span className="text-accent ml-0.5">*</span>}
              </label>
              <input
                type="number"
                step="0.01"
                min="0"
                value={amountStr}
                onChange={(e) => setAmountStr(e.target.value)}
                required
                placeholder="e.g. 350.00"
                className="w-full px-3 py-2 rounded-md text-sm bg-bg-card text-primary border border-border-subtle outline-none focus:border-accent transition-colors placeholder:text-muted"
              />
            </div>
          )}

          <div>
            <label className="block text-xs text-tertiary mb-1">
              Currency{isRequired("currency") && <span className="text-accent ml-0.5">*</span>}
            </label>
            <input
              type="text"
              value={currency}
              onChange={(e) => setCurrency(e.target.value.toUpperCase())}
              required
              placeholder="EUR"
              className="w-full px-3 py-2 rounded-md text-sm bg-bg-card text-primary border border-border-subtle outline-none focus:border-accent transition-colors placeholder:text-muted"
            />
          </div>
        </div>

        {dynamic && (
          <div className="space-y-1.5">
            <label className="block text-xs text-tertiary">Income the rate is charged on</label>
            <div className="grid grid-cols-3 gap-3">
              <input
                type="number"
                step="0.01"
                min="0"
                value={minStr}
                onChange={(e) => setMinStr(e.target.value)}
                placeholder="min"
                className="w-full px-3 py-2 rounded-md text-sm bg-bg-card text-primary border border-border-subtle outline-none focus:border-accent transition-colors placeholder:text-muted"
              />
              <input
                type="number"
                step="0.01"
                min="0"
                value={maxStr}
                onChange={(e) => setMaxStr(e.target.value)}
                placeholder="max"
                className="w-full px-3 py-2 rounded-md text-sm bg-bg-card text-primary border border-border-subtle outline-none focus:border-accent transition-colors placeholder:text-muted"
              />
              <select
                value={period}
                onChange={(e) => setPeriod(e.target.value)}
                className="w-full px-3 py-2 rounded-md text-sm bg-bg-card text-primary border border-border-subtle outline-none focus:border-accent transition-colors"
              >
                {BOUNDS_BASIS_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
              </select>
            </div>
            <p className="text-xs text-tertiary">
              Bounds the income, not the cost. Income above the maximum is free of the contribution.
            </p>
          </div>
        )}

        <div className="grid grid-cols-2 gap-3">
          {!dynamic && (
            <div>
              <label className="block text-xs text-tertiary mb-1">
                Recurrence Period{isRequired("period") && <span className="text-accent ml-0.5">*</span>}
              </label>
              <select
                value={period}
                onChange={(e) => setPeriod(e.target.value)}
                className="w-full px-3 py-2 rounded-md text-sm bg-bg-card text-primary border border-border-subtle outline-none focus:border-accent transition-colors"
              >
                {CYCLE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
              </select>
            </div>
          )}

          <div>
            <label className="block text-xs text-tertiary mb-1">
              Category{isRequired("category") && <span className="text-accent ml-0.5">*</span>}
            </label>
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="w-full px-3 py-2 rounded-md text-sm bg-bg-card text-primary border border-border-subtle outline-none focus:border-accent transition-colors"
            >
              {CATEGORY_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>{opt.label}</option>
              ))}
            </select>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3">
          {[
            { label: "Start Date", value: startDate, set: setStartDate },
            { label: "End Date", value: endDate, set: setEndDate },
          ].map((field) => (
            <div key={field.label}>
              <label className="block text-xs text-tertiary mb-1">
                {field.label} <span className="text-muted">(optional)</span>
              </label>
              <input
                type="date"
                aria-label={field.label}
                max="9999-12-31" // keeps the year to four digits
                value={field.value}
                onChange={(e) => field.set(e.target.value)}
                className="w-full px-3 py-2 rounded-md text-sm bg-bg-card text-primary border border-border-subtle outline-none focus:border-accent transition-colors"
              />
            </div>
          ))}
        </div>

        <label className="flex items-center gap-2.5 cursor-pointer">
          <input
            type="checkbox"
            checked={taxDeductible}
            onChange={(e) => setTaxDeductible(e.target.checked)}
            className="accent-accent"
          />
          <span className="text-sm">Tax deductible</span>
        </label>
      </div>

    </form>
  );
}
