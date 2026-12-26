import { useRef, useState } from "react";
import type { ListKind, RowKey } from "../api/export";

const NOTHING: ReadonlySet<RowKey> = new Set();

/** The modifier keys of a click, as on any mouse event. */
type Modifiers = { shiftKey: boolean; metaKey: boolean; ctrlKey: boolean };

export interface ListSelection {
  kind: ListKind;
  /** Keys of the selected rows, in list order. */
  keys: RowKey[];
  /** The row the keyboard moves from. */
  lead: RowKey | null;
  /** Keys of all rows the list shows, in list order. */
  order: RowKey[];
  /** How many rows the list shows. */
  total: number;
  /** Whether one row always stays selected, because its details are shown. */
  hasDetail: boolean;
  /** False while a form owns the view: the keyboard then leaves the list alone. */
  enabled: boolean;
  has: (key: RowKey) => boolean;
  /** A click: alone selects one row, with Cmd/Ctrl adds or removes it, with Shift extends to it. */
  click: (key: RowKey, modifiers: Modifiers) => void;
  /** Selects only this row. */
  only: (key: RowKey) => void;
  /** Moves up (-1) or down (1), taking the rows along if `extend`. */
  move: (step: -1 | 1, extend: boolean) => void;
  selectAll: () => void;
  /** Back to one row, or to none in a list without details. */
  collapse: () => void;
}

/**
 * Selecting several rows of a list the way the system's own lists do it.
 *
 * `rows` are the visible rows in the order they are shown. In a list with a
 * detail pane, pass the shown record and its setter as `detail`: it is always
 * part of the selection, so choosing another record elsewhere (a new one, or
 * one that navigation opened) leaves only that one selected. Opening a form
 * (`enabled: false`) ends the selection too.
 */
export function useListSelection<T>({ kind, rows, keyOf, detail, enabled = true }: {
  kind: ListKind;
  rows: T[];
  keyOf: (row: T) => RowKey;
  detail?: { shown: T | null; show: (row: T) => void };
  enabled?: boolean;
}): ListSelection {
  const [picked, setPicked] = useState<ReadonlySet<RowKey>>(NOTHING);
  /** The lead when `picked` was chosen. */
  const [pickedLead, setPickedLead] = useState<RowKey | null>(null);
  /** Where a Shift selection starts. */
  const anchor = useRef<RowKey | null>(null);

  const order = rows.map(keyOf);
  const lead = !detail ? pickedLead : detail.shown ? keyOf(detail.shown) : null;
  // Forget a selection that is over. Merely ignored, it would come back later,
  // when its lead is shown again, and cover what is open by then.
  if (picked.size > 0 && (!enabled || lead !== pickedLead)) clear();
  const single = detail && (lead === null || !picked.has(lead));
  const keys = single ? (lead === null ? [] : [lead]) : order.filter((key) => picked.has(key));

  function clear() {
    setPicked(NOTHING);
    setPickedLead(null);
  }

  function select(next: Iterable<RowKey>, nextLead: RowKey) {
    setPicked(new Set(next));
    setPickedLead(nextLead);
    const at = order.indexOf(nextLead);
    if (detail && at >= 0) detail.show(rows[at]);
  }

  function only(key: RowKey) {
    anchor.current = key;
    select([key], key);
  }

  function toggle(key: RowKey) {
    const next = new Set(keys);
    if (!next.delete(key)) {
      anchor.current = key;
      select(next.add(key), key);
      return;
    }
    if (next.size === 0) {
      if (!detail) clear();
      return;
    }
    const left = order.filter((k) => next.has(k));
    const above = left.filter((k) => order.indexOf(k) < order.indexOf(key));
    select(next, key === lead || lead === null ? above.at(-1) ?? left[0] : lead);
  }

  function extendTo(key: RowKey, add: boolean) {
    const start = anchor.current !== null && keys.includes(anchor.current) ? anchor.current : lead;
    if (start === null || !order.includes(start)) return only(key);
    anchor.current = start;
    const [from, to] = [order.indexOf(start), order.indexOf(key)].sort((a, b) => a - b);
    const range = order.slice(from, to + 1);
    select(add ? [...keys, ...range] : range, key);
  }

  return {
    kind, keys, lead, order, enabled,
    total: rows.length,
    hasDetail: detail !== undefined,
    has: (key) => keys.includes(key),
    only,
    click(key, { shiftKey, metaKey, ctrlKey }) {
      if (shiftKey) extendTo(key, metaKey || ctrlKey);
      else if (metaKey || ctrlKey) toggle(key);
      else only(key);
    },
    move(step, extend) {
      if (order.length === 0) return;
      const at = lead === null ? -1 : order.indexOf(lead);
      const to = at < 0 ? (step > 0 ? 0 : order.length - 1) : Math.min(Math.max(at + step, 0), order.length - 1);
      if (extend) extendTo(order[to], false);
      else only(order[to]);
    },
    selectAll() {
      if (order.length === 0) return;
      select(order, lead !== null && order.includes(lead) ? lead : order[0]);
    },
    collapse: clear,
  };
}
