import { useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { Wallet, X } from "lucide-react";
import { formatAmount } from "../../api/entity";
import { angleOf, arcPath, dialScale, dragTo, pointAt, reachFor, snap, valueAt } from "./dial";

const WIDTH = 300;
const CENTER = WIDTH / 2;
const HEIGHT = 258; // cut off below the ends of the ring
const RADIUS = 124;
const RING = 16;
const TICKS = { outer: RADIUS - RING / 2 - 8, minor: 4, major: 8 };
const TRACK_SHARE = 24; // percent of a zone's colour where the ring is not filled

const COVERED = "var(--color-status-success)";
const OPEN = "var(--color-status-warning)";
const ABOVE = "var(--color-status-danger)";
const PLAIN = "var(--color-accent)";

/** A salary the user set. Its amount is null if it was set in another currency and there is no exchange rate. */
export interface SetSalary { amount: number | null; setAmount: number; setCurrency: string }

interface SalaryDialProps {
  /** The estimates, or null without a tax model. The ring then has no zones, and noTax says why. */
  conservative: number | null;
  optimistic: number | null;
  noTax: string;
  /** Average monthly revenue, net of VAT. */
  revenue: number;
  /** How far to go without an income to go by, in the same currency. */
  typical: number;
  currency: string;
  /** Null until the user sets a salary: the dial then shows the conservative estimate. */
  target: SetSalary | null;
  /** Saves a salary, or clears it (null). */
  onChange: (amount: number | null) => Promise<void>;
}

/** What the user pays themselves each month, set by turning a dial. Its ring shows what the income covers. */
export function SalaryDial(props: SalaryDialProps) {
  const { conservative, optimistic, noTax, revenue, typical, currency, target, onChange } = props;
  const [draft, setDraft] = useState<number | null>(null);
  // Kept while the page is open, so that the knob stays where it is let go.
  const [scale, setScale] = useState(() => dialScale(reachFor(optimistic ?? revenue, target?.amount ?? null, typical)));
  const edits = useRef(0);
  const dragging = useRef(false);
  const svg = useRef<SVGSVGElement>(null);

  const { max, step } = scale;
  const isSet = draft !== null || target !== null;
  const value = draft ?? (target ? target.amount ?? 0 : Math.max(0, conservative ?? 0));
  const shown =
    draft === null && target?.amount === null ? formatAmount(target.setAmount, target.setCurrency)
    : !isSet && conservative === null ? "—"
    : formatAmount(value, currency);

  const judged = conservative !== null && optimistic !== null && revenue > 0;
  const covered = Math.min(max, Math.max(0, conservative ?? 0));
  const open = Math.min(max, Math.max(covered, optimistic ?? 0));
  const zones = !judged ? [{ from: 0, to: max, color: PLAIN }] : [
    { from: 0, to: covered, color: COVERED },
    { from: covered, to: open, color: OPEN },
    { from: open, to: max, color: ABOVE },
  ].filter((z) => z.to > z.from);
  const status =
    !judged || value <= 0 ? null
    : value <= conservative ? { color: COVERED, text: "Covered by received payments" }
    : value <= optimistic ? { color: OPEN, text: "Covered once open invoices are paid" }
    : { color: ABOVE, text: "More than your income covers" };

  function pointed(e: PointerEvent): number {
    const box = svg.current!.getBoundingClientRect();
    return valueAt(e.clientX - box.left - box.width / 2, e.clientY - box.top - (box.height * CENTER) / HEIGHT, max);
  }

  function edit(amount: number) {
    edits.current += 1;
    setDraft(amount);
  }

  async function save(amount: number | null) {
    // At its end the dial goes on: there is room for more the next time.
    if (amount === max) setScale(dialScale(max * 2));
    // The draft stays up until the saved salary has replaced it, unless it was edited again meanwhile.
    const saved = edits.current;
    await onChange(amount);
    if (edits.current === saved) setDraft(null);
  }

  function clear() {
    edits.current += 1;
    save(null);
  }

  function onPointerDown(e: PointerEvent<SVGElement>) {
    if (e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    dragging.current = true;
    edit(snap(pointed(e), scale));
  }

  function onPointerMove(e: PointerEvent) {
    if (!dragging.current) return;
    if (e.buttons & 1) edit(snap(dragTo(value, pointed(e), max), scale));
    else onPointerEnd(); // let go where the page did not see it
  }

  function onPointerEnd() {
    if (!dragging.current) return;
    dragging.current = false;
    if (draft !== null) save(draft);
  }

  /** Keys save once they are let go, not at every step while held down. */
  function onKeysDone() {
    if (draft !== null && !dragging.current) save(draft);
  }

  function onKeyDown(e: KeyboardEvent) {
    const moved: Record<string, number> = {
      ArrowUp: value + step, ArrowRight: value + step, ArrowDown: value - step, ArrowLeft: value - step,
      PageUp: value + 10 * step, PageDown: value - 10 * step, Home: 0, End: max,
    };
    if (!(e.key in moved)) return;
    e.preventDefault();
    edit(snap(moved[e.key], scale));
  }

  const knob = pointAt(angleOf(value, max), CENTER, RADIUS);
  const ticks = Array.from({ length: max / step / 2 + 1 }, (_, i) => ({ at: i * 2 * step, major: i % 5 === 0 }));
  const track = (color: string) => `color-mix(in srgb, ${color} ${TRACK_SHARE}%, var(--color-bg-content))`;
  const first = pointAt(angleOf(0, max), CENTER, RADIUS);
  const last = pointAt(angleOf(max, max), CENTER, RADIUS);

  return (
    <div>
      <div className="flex items-center gap-2 mb-2 h-5">
        <Wallet size={16} className="text-secondary" />
        <h2 className="text-sm font-semibold">Monthly Salary</h2>
        {target !== null && <ClearSalary onClear={clear} />}
      </div>
      <div className="bg-surface-overlay rounded-lg px-6 pt-6 pb-5">
        <div className="relative mx-auto" style={{ maxWidth: WIDTH }}>
          <svg
            ref={svg}
            viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
            className="group block w-full outline-none select-none"
            role="slider"
            tabIndex={0}
            aria-label="Monthly salary"
            aria-valuemin={0}
            aria-valuemax={max}
            aria-valuenow={Math.round(value)}
            aria-valuetext={
              !isSet && conservative === null ? "Not set"
              : `${shown} per month${isSet ? "" : ", estimated"}${status ? `. ${status.text}` : ""}`
            }
            onKeyDown={onKeyDown}
            onKeyUp={onKeysDone}
            onBlur={onKeysDone}
          >
            {/* The ring's rounded ends, under the butt-ended zones. */}
            <circle cx={first.x} cy={first.y} r={RING / 2} fill={value > 0 ? zones[0].color : track(zones[0].color)} />
            <circle cx={last.x} cy={last.y} r={RING / 2} fill={track(zones[zones.length - 1].color)} />
            {zones.map((z) => (
              <g key={z.color} fill="none" strokeWidth={RING}>
                <path d={arcPath(angleOf(z.from, max), angleOf(z.to, max), CENTER, RADIUS)} stroke={track(z.color)} />
                {value > z.from && (
                  <path d={arcPath(angleOf(z.from, max), angleOf(Math.min(value, z.to), max), CENTER, RADIUS)} stroke={z.color} />
                )}
              </g>
            ))}

            {ticks.map(({ at, major }) => {
              const a = pointAt(angleOf(at, max), CENTER, TICKS.outer);
              const b = pointAt(angleOf(at, max), CENTER, TICKS.outer - (major ? TICKS.major : TICKS.minor));
              return (
                <line key={at} x1={a.x} y1={a.y} x2={b.x} y2={b.y} strokeWidth={major ? 1.5 : 1} strokeLinecap="round"
                  stroke={at <= value ? "var(--color-tertiary)" : "var(--color-muted)"} opacity={at <= value ? 0.9 : 0.35} />
              );
            })}

            <g style={{ filter: "drop-shadow(0 1px 3px rgba(0, 0, 0, 0.35))" }}>
              <circle cx={knob.x} cy={knob.y} r={15} fill="#ffffff" />
            </g>
            <circle cx={knob.x} cy={knob.y} r={5} fill={status?.color ?? (judged ? "var(--color-status-neutral)" : PLAIN)} opacity={isSet ? 1 : 0.35} />
            <circle
              cx={knob.x} cy={knob.y} r={19} fill="none" stroke="var(--color-accent)" strokeWidth={2.5}
              className="opacity-0 group-focus-visible:opacity-100"
            />

            {/* What the pointer can grab: the ring with some room around it, and the knob. */}
            <path
              d={arcPath(angleOf(0, max), angleOf(max, max), CENTER, RADIUS)}
              fill="none" stroke="transparent" strokeWidth={RING + 26} strokeLinecap="round" pointerEvents="stroke"
              className="cursor-grab active:cursor-grabbing touch-none"
              onPointerDown={onPointerDown}
              onPointerMove={onPointerMove}
              onPointerUp={onPointerEnd}
              onPointerCancel={onPointerEnd}
              onLostPointerCapture={onPointerEnd}
            />
          </svg>

          <div className="absolute inset-x-0 -translate-y-1/2 text-center pointer-events-none" style={{ top: `${(100 * CENTER) / HEIGHT}%` }}>
            {/* Long amounts, such as "NOK 48,000", shrink to stay clear of the ticks. */}
            <div className={`font-semibold tracking-tight leading-tight ${isSet ? "text-primary" : "text-muted"}`}
              style={{ fontSize: Math.min(36, 290 / shown.length) }}>
              {shown}
            </div>
            <div className="text-sm text-muted mt-0.5">{isSet || conservative === null ? "per month" : "estimated per month"}</div>
          </div>
        </div>

        <div className="flex items-center justify-center gap-1.5 min-h-5 mt-1 text-xs text-center text-secondary">
          {status ? <><Dot color={status.color} />{status.text}</> : noTax}
        </div>

        {conservative !== null && optimistic !== null && (
          <div className="mt-5 pt-4 border-t border-border-subtle grid grid-cols-2 text-center">
            <Estimate label="Conservative" amount={formatAmount(conservative, currency)} color={COVERED} />
            <Estimate label="Optimistic" amount={formatAmount(optimistic, currency)} color={OPEN} />
          </div>
        )}
      </div>
    </div>
  );
}

function ClearSalary({ onClear }: { onClear: () => void }) {
  return (
    <button
      onClick={onClear}
      title="Clear your salary and leave it out of the cash flow forecast"
      className="ml-auto flex items-center gap-1 px-1.5 h-5 rounded text-xs text-muted hover:text-primary hover:bg-bg-hover transition-colors"
    >
      <X size={12} /> Clear
    </button>
  );
}

function Dot({ color }: { color: string }) {
  return <span className="w-2 h-2 rounded-full shrink-0" style={{ background: color }} />;
}

function Estimate({ label, amount, color }: { label: string; amount: string; color: string }) {
  return (
    <div>
      <div className="text-sm font-medium text-primary">{amount}</div>
      <div className="flex items-center justify-center gap-1.5 text-xs text-muted"><Dot color={color} />{label}</div>
    </div>
  );
}
