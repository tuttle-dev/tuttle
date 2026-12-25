import { useRef, useState } from "react";
import type { ListKind, RowKey } from "../api/export";

/** The modifier keys of a click, as on any mouse event. */
type Modifiers = { shiftKey: boolean; metaKey: boolean; ctrlKey: boolean };

export interface ListSelection {
  kind: ListKind;
  /** Keys of the selected rows, in list order. */
  keys: RowKey[];
  /** The row the keyboard moves from. */
  lead: RowKey | null;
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
 * one that navigation opened) leaves only that one selected.
 */
export function useListSelection<T>({ kind, rows, keyOf, detail, enabled = true }: {
  kind: ListKind;
  rows: T[];
  keyOf: (row: T) => RowKey;
  detail?: { shown: T | null; show: (row: T) => void };
  enabled?: boolean;
}): ListSelection {
  const [picked, setPicked] = useState<ReadonlySet<RowKey>>(new Set());
  const [ownLead, setOwnLead] = useState<RowKey | null>(null);
  /** Where a Shift selection starts. */
  const anchor = useRef<RowKey | null>(null);

  const order = rows.map(keyOf);
  const lead = !detail ? ownLead : detail.shown ? keyOf(detail.shown) : null;
  const single = detail && (lead === null || !picked.has(lead));
  const keys = single ? (lead === null ? [] : [lead]) : order.filter((key) => picked.has(key));

  function select(next: Iterable<RowKey>, nextLead: RowKey | null) {
    setPicked(new Set(next));
    if (!detail) setOwnLead(nextLead);
    else if (nextLead !== null) detail.show(rows[order.indexOf(nextLead)]);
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
      if (!detail) select([], null);
      return;
    }
    const left = order.filter((k) => next.has(k));
    const above = left.filter((k) => order.indexOf(k) < order.indexOf(key));
    select(next, key === lead ? above.at(-1) ?? left[0] : lead);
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
    kind, keys, lead, enabled,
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
      setPicked(new Set(order));
      if (!detail) setOwnLead(lead ?? order[0]);
    },
    collapse() {
      setPicked(new Set());
      if (!detail) setOwnLead(null);
    },
  };
}
