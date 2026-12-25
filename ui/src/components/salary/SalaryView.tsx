import { useEffect, useState } from "react";
import { Wallet, BarChart3 } from "lucide-react";
import { rpc } from "../../api/rpc";
import { EmptyStateIntro } from "../shared/EmptyStateIntro";
import { LoadError, LoadingState } from "../shared/LoadStates";
import { PageLayout } from "../shared/ToolbarButtons";
import { UnconvertedNote } from "../shared/UnconvertedNote";
import { ClearSalary, SalaryDial } from "./SalaryDial";
import type { Entity } from "../../api/types";
import { num, maybeNum, str, formatAmount, type DynamicLine } from "../../api/entity";

function fmtMonth(iso: string): string {
  const [year, month] = iso.split("-").map(Number);
  return new Date(year, month - 1, 1).toLocaleDateString("en-US", { month: "short", year: "numeric" });
}

type SalaryData = {
  // Null without tax rules: the core then gives no salary, and noTax says why.
  conservative: number | null;
  optimistic: number | null;
  grossMonthly: number;
  monthlyExpenses: number;
  dynamicLines: DynamicLine[];
  incomeTaxReserve: number | null;
  vatReserve: number;
  conversionFee: number;
  periodStart: string;
  periodEnd: string;
  currency: string;
  noTax: string;
  unconverted: string[];
};

export function SalaryView() {
  const [salary, setSalary] = useState<SalaryData | null>(null);
  const [target, setTarget] = useState<number | null>(null); // null until the user sets a salary
  const [saveError, setSaveError] = useState("");
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);

  useEffect(() => { load(); }, []);

  async function load() {
    setLoading(true);
    setLoadFailed(false);
    const res = await rpc<Entity>("salary.get_effective_salary");
    setLoadFailed(!res.ok);
    if (res.ok && res.data) {
      const d = res.data as Entity;
      const sal = d.salary as Entity | undefined;
      const cur = (d.currency as string) || "EUR";
      if (sal) {
        const con = maybeNum(sal, "conservative_monthly");
        const opt = maybeNum(sal, "optimistic_monthly");
        setSalary({
          conservative: con,
          optimistic: opt,
          grossMonthly: num(sal, "gross_monthly"),
          monthlyExpenses: num(sal, "monthly_expenses"),
          dynamicLines: (sal.dynamic_expenses as DynamicLine[]) || [],
          incomeTaxReserve: maybeNum(sal, "income_tax_reserve_monthly"),
          vatReserve: num(sal, "vat_reserve_monthly"),
          conversionFee: num(sal, "conversion_fee_monthly"),
          periodStart: str(sal, "period_start"),
          periodEnd: str(sal, "period_end"),
          currency: cur,
          noTax: str(sal, "tax_unavailable_reason"),
          unconverted: (sal.unconverted as string[]) || [],
        });
        const set = d.salary_target as Entity | null;
        setTarget(set && maybeNum(set, "amount"));
      }
    }
    setLoading(false);
  }

  /** Saves the salary, or clears it (null). */
  async function changeTarget(amount: number | null): Promise<void> {
    const res = amount === null ? await rpc("salary.clear_salary") : await rpc("salary.set_salary", { amount });
    setSaveError(res.ok ? "" : res.error || "Your salary could not be saved. Try again.");
    if (res.ok) setTarget(amount);
  }

  if (loadFailed) return <PageLayout title="Salary" fallback={<LoadError what="your salary" onRetry={load} />} />;
  if (loading) return <PageLayout title="Salary" fallback={<LoadingState />} />;
  if (!salary) {
    return (
      <PageLayout title="Salary" fallback={
        <EmptyStateIntro icon={Wallet} description="Your effective salary is what remains after taxes and business expenses — your actual take-home as a freelancer." />
      } />
    );
  }

  return (
    <PageLayout title="Salary" className="grid gap-6 items-start @4xl:grid-cols-2">
      {salary.conservative === null || salary.optimistic === null ? (
        <NoSalary reason={salary.noTax} target={target} currency={salary.currency} onClear={() => changeTarget(null)} />
      ) : (
        <SalaryDial conservative={salary.conservative} optimistic={salary.optimistic} currency={salary.currency}
          target={target} onChange={changeTarget} />
      )}
      <MonthlyBreakdown salary={salary} />
      {saveError && <p role="alert" className="text-xs text-status-danger @4xl:col-span-2">{saveError}</p>}
      <UnconvertedNote items={salary.unconverted} className="@4xl:col-span-2" />
    </PageLayout>
  );
}

/** Without a tax model there is no estimate to set a salary by. One set before still counts, and can be cleared. */
function NoSalary({ reason, target, currency, onClear }: {
  reason: string; target: number | null; currency: string; onClear: () => void;
}) {
  return (
    <div>
      <div className="flex items-center gap-2 mb-2 h-5">
        <Wallet size={16} className="text-secondary" />
        <h2 className="text-sm font-semibold">Monthly Salary</h2>
        {target !== null && <ClearSalary onClear={onClear} />}
      </div>
      <div className="bg-surface-overlay rounded-lg px-6 py-8 text-center">
        <div className="text-4xl font-bold mb-1 text-muted">{target === null ? "—" : formatAmount(target, currency)}</div>
        <div className="text-sm text-muted">{reason}</div>
      </div>
    </div>
  );
}

function MonthlyBreakdown({ salary }: { salary: SalaryData }) {
  const { optimistic, grossMonthly: gross, vatReserve, incomeTaxReserve, monthlyExpenses, dynamicLines, conversionFee, periodStart, periodEnd, currency } = salary;
  if (gross <= 0) return null;
  const from = periodStart ? fmtMonth(periodStart) : "";
  const to = periodEnd ? fmtMonth(periodEnd) : "";
  const period = from === to ? from : `${from} – ${to}`;

  // A null amount is a figure the core could not estimate: "—", no bar.
  const items: { label: string; amount: number | null; color: string; bold?: boolean }[] = [
    { label: "Gross Revenue / month", amount: gross, color: "var(--color-status-info)" },
    { label: "VAT (to remit)", amount: vatReserve, color: "var(--color-status-warning)" },
    { label: "Est. Income Tax", amount: incomeTaxReserve, color: "var(--color-status-warning)" },
    ...(monthlyExpenses > 0
      ? [{ label: "Fixed Recurring Expenses", amount: monthlyExpenses, color: "var(--color-status-warning)" }]
      : []),
    ...dynamicLines.map((line) => ({
      label: `${line.title} (${line.rate}%)`,
      amount: line.amount,
      color: "var(--color-status-warning)",
    })),
    ...(conversionFee > 0
      ? [{ label: "Currency Conversion", amount: conversionFee, color: "var(--color-status-warning)" }]
      : []),
    { label: "= Available Salary", amount: optimistic, color: optimistic === null ? "var(--color-muted)" : optimistic >= 0 ? "var(--color-status-success)" : "var(--color-status-danger)", bold: true },
  ];

  return (
    <div>
      <div className="flex items-center gap-2 mb-2 h-5">
        <BarChart3 size={16} className="text-secondary" />
        <h2 className="text-sm font-semibold">Monthly Breakdown</h2>
        {period && <span className="text-xs text-muted ml-auto">Average, {period}</span>}
      </div>
      <div className="bg-surface-overlay rounded-lg p-4 space-y-1">
        {items.map((item, i) => {
          const pct = item.amount === null ? 0 : Math.max(Math.abs(item.amount) / gross, 0.02);
          const shown = item.amount === null ? "—" : `${item.amount < 0 ? "−" : ""}${formatAmount(Math.abs(item.amount), currency)}`;
          return (
            <div key={i} className="py-1">
              <div className="flex justify-between mb-0.5">
                <span className={`text-sm ${item.bold ? "font-semibold" : ""}`}>{item.label}</span>
                <span className={`text-sm ${item.bold ? "font-semibold" : ""}`} style={{ color: item.color }}>
                  {shown}
                </span>
              </div>
              <div className={`w-full rounded-sm bg-border-subtle overflow-hidden ${item.bold ? "h-2" : "h-1.5"}`}>
                <div className="h-full rounded-sm" style={{ width: `${pct * 100}%`, backgroundColor: item.color }} />
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
