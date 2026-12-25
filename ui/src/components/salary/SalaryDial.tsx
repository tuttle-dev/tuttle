import { useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { Wallet, X } from "lucide-react";
import { formatAmount } from "../../api/entity";
import { angleOf, arcPath, dialScale, dragTo, pointAt, snap, valueAt } from "./dial";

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

interface SalaryDialProps {
  conservative: number;
  optimistic: number;
  currency: string;
  /** The salary the user set, or null: the dial then shows the conservative estimate. */
  target: number | null;
  /** Saves a salary, or clears it (null). */
  onChange: (amount: number | null) => Promise<void>;
}

/** What the user pays themselves each month, set by turning a dial. Its ring shows what the income covers. */
export function SalaryDial({ conservative, optimistic, currency, target, onChange }: SalaryDialProps) {
  const [draft, setDraft] = useState<number | null>(null);
  const dragging = useRef(false);
  const svg = useRef<SVGSVGElement>(null);

  const scale = dialScale(Math.max(optimistic * 1.25, target ?? 0));
  const { max, step } = scale;
  const value = draft ?? target ?? Math.max(0, conservative);
  const isSet = draft !== null || target !== null;

  const covered = Math.min(max, Math.max(0, conservative));
  const open = Math.min(max, Math.max(covered, optimistic));
  const zones = [
    { from: 0, to: covered, color: COVERED },
    { from: covered, to: open, color: OPEN },
    { from: open, to: max, color: ABOVE },
  ].filter((z) => z.to > z.from);
  const status =
    value <= 0 ? null
    : value <= conservative ? { color: COVERED, text: "Covered by received payments" }
    : value <= optimistic ? { color: OPEN, text: "Covered once open invoices are paid" }
    : { color: ABOVE, text: "More than your income covers" };

  function pointed(e: PointerEvent): number {
    const box = svg.current!.getBoundingClientRect();
    return valueAt(e.clientX - box.left - box.width / 2, e.clientY - box.top - (box.height * CENTER) / HEIGHT, max);
  }

  async function save(amount: number | null) {
    // The draft stays up until the saved salary has replaced it, so the dial does not jump back.
    await onChange(amount);
    if (!dragging.current) setDraft(null);
  }

  function onPointerDown(e: PointerEvent<SVGElement>) {
    if (e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    dragging.current = true;
    setDraft(snap(pointed(e), scale));
  }

  function onPointerMove(e: PointerEvent) {
    if (dragging.current) setDraft(snap(dragTo(value, pointed(e), max), scale));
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
    setDraft(snap(moved[e.key], scale));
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
        {target !== null && <ClearSalary onClear={() => save(null)} />}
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
            aria-valuemin={step}
            aria-valuemax={max}
            aria-valuenow={Math.round(value)}
            aria-valuetext={`${formatAmount(value, currency)} per month${isSet ? "" : ", estimated"}${status ? `. ${status.text}` : ""}`}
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
            <circle cx={knob.x} cy={knob.y} r={5} fill={status?.color ?? "var(--color-status-neutral)"} opacity={isSet ? 1 : 0.35} />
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
            />
          </svg>

          <div className="absolute inset-x-0 -translate-y-1/2 text-center pointer-events-none" style={{ top: `${(100 * CENTER) / HEIGHT}%` }}>
            <div className={`text-4xl font-semibold tracking-tight ${isSet ? "text-primary" : "text-muted"}`}>
              {formatAmount(value, currency)}
            </div>
            <div className="text-sm text-muted mt-0.5">{isSet ? "per month" : "estimated per month"}</div>
          </div>
        </div>

        <div className="flex items-center justify-center gap-1.5 h-5 mt-1 text-xs text-secondary">
          {status && <><Dot color={status.color} />{status.text}</>}
        </div>

        <div className="mt-5 pt-4 border-t border-border-subtle grid grid-cols-2 text-center">
          <Estimate label="Conservative" amount={formatAmount(conservative, currency)} color={COVERED} />
          <Estimate label="Optimistic" amount={formatAmount(optimistic, currency)} color={OPEN} />
        </div>
      </div>
    </div>
  );
}

export function ClearSalary({ onClear }: { onClear: () => void }) {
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
