/**
 * The geometry of a round dial: an arc open at the bottom, with 0 at its lower
 * left and the maximum at its lower right. Angles are degrees clockwise from the top.
 */

const START = -135;
const SWEEP = 270;

/** A dial's range and the step it snaps to, both round numbers. */
export interface DialScale { max: number; step: number }

/**
 * How far the dial goes: a quarter beyond the *income* or the salary already set, whichever is higher.
 * Without an income to go by, beyond a *typical* salary instead.
 */
export function reachFor(income: number, set: number | null, typical: number): number {
  return Math.max(income > 0 ? income : typical, set ?? 0) * 1.25;
}

/** A scale up to at least *reach*, in about a hundred steps of 1, 2 or 5 times a power of ten. */
export function dialScale(reach: number): DialScale {
  const rough = reach / 100;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = Math.max(1, [1, 2, 5, 10].map((m) => m * power).find((s) => s >= rough * 0.999) ?? 10 * power);
  return { max: Math.ceil(reach / (step * 10)) * step * 10, step };
}

/** *value* on the nearest step of the scale. The lowest is one step, since 0 is no setting. */
export function snap(value: number, { max, step }: DialScale): number {
  return Math.min(max, Math.max(step, Math.round(value / step) * step));
}

export function angleOf(value: number, max: number): number {
  return START + SWEEP * Math.min(1, Math.max(0, value / max));
}

/** The value the pointer at (*dx*, *dy*) from the centre points to. In the gap at the bottom, the nearer end. */
export function valueAt(dx: number, dy: number, max: number): number {
  const angle = (Math.atan2(dx, -dy) * 180) / Math.PI;
  return (Math.min(SWEEP, Math.max(0, angle - START)) / SWEEP) * max;
}

/** Where a dragged dial goes from *from*: a pointer crossing the gap stays at the end it came from. */
export function dragTo(from: number, to: number, max: number): number {
  if (Math.abs(to - from) <= max / 2) return to;
  return from > max / 2 ? max : 0;
}

export function pointAt(angle: number, center: number, radius: number): { x: number; y: number } {
  const rad = (angle * Math.PI) / 180;
  return { x: center + radius * Math.sin(rad), y: center - radius * Math.cos(rad) };
}

/** The SVG path of the arc between two angles. */
export function arcPath(from: number, to: number, center: number, radius: number): string {
  const a = pointAt(from, center, radius);
  const b = pointAt(to, center, radius);
  return `M ${a.x} ${a.y} A ${radius} ${radius} 0 ${to - from > 180 ? 1 : 0} 1 ${b.x} ${b.y}`;
}
