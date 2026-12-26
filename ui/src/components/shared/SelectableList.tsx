import { createContext, useContext, useEffect, useRef, type MouseEvent, type ReactNode } from "react";
import { Copy, FileSpreadsheet, FileText, Files, Table2, X } from "lucide-react";
import { copyRows, countLabel, exportRows, EXPORT_FORMATS, type ExportFormat, type RowKey } from "../../api/export";
import type { ListSelection } from "../../hooks/useListSelection";
import { useStatusBar } from "./status-bar-context";

/*
 * Lists whose rows can be selected, copied and exported. A view calls
 * `useListSelection`, wraps its rows in a `SelectableList` (`ListDetailLayout`
 * does so) and builds each row from `ListRow`, or spreads `useRow` onto its own
 * element. Everything else follows: clicks and keys, Copy, the context menu,
 * and the actions for the selected rows.
 */

const SelectionContext = createContext<ListSelection | null>(null);

const FORMAT_ICONS: Record<ExportFormat, typeof FileText> = { xlsx: FileSpreadsheet, csv: Table2, pdf: FileText };

/** Copying and exporting rows, reported in the status bar. */
function useRowActions(selection: ListSelection) {
  const { showMessage } = useStatusBar();
  const { kind } = selection;

  async function copy(keys: RowKey[] = selection.keys) {
    const { ok, message } = await copyRows(kind, keys);
    showMessage(message, { type: ok ? "success" : "error" });
  }

  async function save(format: ExportFormat, keys: RowKey[] = selection.keys) {
    const outcome = await exportRows(kind, keys, format);
    if (outcome) showMessage(outcome.message, { type: outcome.ok ? "success" : "error" });
  }

  async function openMenu(keys: RowKey[]) {
    const choice = await window.tuttle.showContextMenu([
      { id: "copy", label: keys.length > 1 ? `Copy ${countLabel(kind, keys.length)}` : "Copy", accelerator: "CmdOrCtrl+C" },
      null,
      ...EXPORT_FORMATS.map((f) => ({ id: f.id as string, label: `Export to ${f.label}…` })),
      null,
      { id: "all", label: "Select all", accelerator: "CmdOrCtrl+A" },
    ]);
    if (choice === "copy") copy(keys);
    else if (choice === "all") selection.selectAll();
    else if (choice) save(choice as ExportFormat, keys);
  }

  return { copy, save, openMenu };
}

function isTyping(target: EventTarget | null): boolean {
  return target instanceof Element && target.closest("input, textarea, select, [contenteditable]") !== null;
}

/** Up and down do nothing in a search field, so there they move through what it found. */
function isSearching(target: EventTarget | null): boolean {
  return target instanceof Element && target.closest("[data-list-search]") !== null;
}

/** Where the arrow keys scroll or choose, once the keyboard has got there. */
function hasOwnArrowKeys(target: EventTarget | null): boolean {
  return target instanceof Element && target.closest("[data-detail-pane], [role=radiogroup]") !== null;
}

/** Something covers the list: a dialog, the tour. */
function isCovered(): boolean {
  return document.querySelector("[data-modal]") !== null;
}

function rowId(key: RowKey): string {
  return `row-${key}`;
}

/** Whether all of a row can be seen: not scrolled away, nor behind a heading that stays in place. */
function isInView(key: RowKey): boolean {
  const row = document.getElementById(rowId(key));
  if (!row) return false;
  const { left, top, bottom, width } = row.getBoundingClientRect();
  return [top + 3, bottom - 3].every((y) => row.contains(document.elementFromPoint(left + width / 2, y)));
}

function hasSelectedText(): boolean {
  return !(window.getSelection()?.isCollapsed ?? true);
}

/** The rows of a list. Handles the keyboard and Copy for the whole view, so neither needs a click into the list first. */
export function SelectableList({ selection, className = "", children }: {
  selection: ListSelection;
  className?: string;
  children: ReactNode;
}) {
  const list = useRef<HTMLDivElement>(null);
  const { copy } = useRowActions(selection);
  const latest = useRef({ selection, copy });
  latest.current = { selection, copy };
  // Set by a key press, so that only the keyboard scrolls the list.
  const follow = useRef(false);
  // A clicked button keeps the focus, but the arrow keys are still meant for the list.
  const clicked = useRef(false);

  useEffect(() => {
    if (!follow.current) return;
    follow.current = false;
    list.current?.querySelector("[data-lead]")?.scrollIntoView({ block: "nearest" });
  }, [selection.lead]);

  useEffect(() => {
    function onPointerDown() {
      clicked.current = true;
    }
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Tab") clicked.current = false;
      const { selection } = latest.current;
      if (e.defaultPrevented || e.isComposing || !selection.enabled || isCovered()) return;
      const step = e.key === "ArrowUp" ? -1 : e.key === "ArrowDown" ? 1 : null;
      const leavesSearch = step !== null && !e.shiftKey && isSearching(e.target);
      if (isTyping(e.target) && !leavesSearch) return;
      if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "a") {
        e.preventDefault();
        window.getSelection()?.removeAllRanges();
        selection.selectAll();
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "Escape" && selection.keys.length > (selection.hasDetail ? 1 : 0)) {
        e.preventDefault();
        selection.collapse();
        return;
      }
      if (step === null || selection.total === 0 || (!clicked.current && hasOwnArrowKeys(e.target))) return;
      e.preventDefault();
      list.current?.focus({ preventScroll: true });
      follow.current = true;
      // With nothing selected, start from what is on screen, not from the top of a long list.
      const visible = selection.keys.length === 0 ? selection.order.filter(isInView) : [];
      const start = step > 0 ? visible[0] : visible.at(-1);
      if (start !== undefined) selection.only(start);
      else selection.move(step, e.shiftKey);
    }
    // Select All in the Edit menu arrives as a text selection that starts at the body.
    function onSelectStart(e: Event) {
      const { selection } = latest.current;
      if (e.target !== document.body || !selection.enabled || isCovered()) return;
      e.preventDefault();
      window.getSelection()?.removeAllRanges();
      selection.selectAll();
    }
    // Also fired by the Copy item of the Edit menu.
    function onCopy(e: ClipboardEvent) {
      const { selection, copy } = latest.current;
      if (!selection.enabled || selection.keys.length === 0 || isTyping(e.target) || hasSelectedText() || isCovered()) return;
      e.preventDefault();
      copy();
    }
    window.addEventListener("pointerdown", onPointerDown, true);
    window.addEventListener("keydown", onKeyDown);
    document.addEventListener("selectstart", onSelectStart);
    document.addEventListener("copy", onCopy);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("selectstart", onSelectStart);
      document.removeEventListener("copy", onCopy);
    };
  }, []);

  return (
    <SelectionContext.Provider value={selection}>
      <div ref={list} role="listbox" aria-multiselectable tabIndex={selection.hasDetail ? 0 : -1}
        aria-activedescendant={selection.lead !== null ? rowId(selection.lead) : undefined}
        // Without a detail pane, the SelectionBar covers the end of what is in view.
        className={`outline-none ${selection.hasDetail ? "" : "**:[[role=option]]:scroll-mb-20"} ${className}`}>
        {children}
      </div>
    </SelectionContext.Provider>
  );
}

/**
 * What makes an element a row: spread `props` onto it. `onOpen` is what a plain
 * click does where that is something other than selecting the row.
 */
export function useRow(rowKey: RowKey, onOpen?: () => void) {
  const selection = useContext(SelectionContext);
  if (!selection) throw new Error("A row needs a SelectableList around it.");
  const { openMenu } = useRowActions(selection);
  const isSelected = selection.has(rowKey);

  return {
    isSelected,
    props: {
      id: rowId(rowKey),
      role: "option",
      "aria-selected": isSelected,
      "data-lead": selection.lead === rowKey || undefined,
      // Shift+click would select the text in between.
      onMouseDown: (e: MouseEvent) => { if (e.shiftKey) e.preventDefault(); },
      onClick: (e: MouseEvent) => {
        const text = window.getSelection();
        if (text && !text.isCollapsed) {
          // The end of a drag across the row's own text is not a click on the row.
          if (e.currentTarget.contains(text.anchorNode)) return;
          text.removeAllRanges();
        }
        if (onOpen && !e.shiftKey && !e.metaKey && !e.ctrlKey) onOpen();
        else selection.click(rowKey, e);
      },
      onContextMenu: (e: MouseEvent) => {
        e.preventDefault();
        if (!isSelected) selection.only(rowKey);
        openMenu(isSelected ? selection.keys : [rowKey]);
      },
    },
  };
}

/** A row of a list with a detail pane. `className` lays out its content. */
export function ListRow({ rowKey, highlighted, className = "", children }: {
  rowKey: RowKey;
  /** Marks a row the user was sent to, or has just created. */
  highlighted?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const { isSelected, props } = useRow(rowKey);
  const surface = isSelected ? "bg-bg-selected border-b-border-subtle"
    : highlighted ? "bg-accent/10 border-b-accent/30"
    : "border-b-border-subtle hover:bg-bg-hover";
  return (
    <div {...props} className={`w-full text-left border-b transition-colors select-none cursor-default ${surface} ${className}`}>
      {children}
    </div>
  );
}

const ACTION = "flex items-center gap-1.5 h-7 px-2.5 rounded-md text-xs font-medium whitespace-nowrap border border-border-subtle text-secondary hover:text-primary hover:bg-bg-hover transition-colors";

/** Copy, and Export to each format, for the selected rows. */
function SelectionActions({ selection }: { selection: ListSelection }) {
  const { copy, save } = useRowActions(selection);
  return (
    <>
      <button type="button" onClick={() => copy()} className={ACTION}><Copy size={13} />Copy</button>
      <span className="ml-2 mr-0.5 text-xs text-tertiary whitespace-nowrap">Export to</span>
      {EXPORT_FORMATS.map(({ id, label }) => {
        const Icon = FORMAT_ICONS[id];
        return (
          <button key={id} type="button" onClick={() => save(id)} aria-label={`Export to ${label}`} className={ACTION}>
            <Icon size={13} />{label}
          </button>
        );
      })}
    </>
  );
}

/** Stands in for the detail pane while several rows are selected. */
export function SelectionSummary({ selection }: { selection: ListSelection }) {
  return (
    <div className="flex flex-col items-center justify-center h-full gap-4 p-6">
      <Files size={36} strokeWidth={1.2} className="text-tertiary" />
      <div className="text-sm font-medium">{countLabel(selection.kind, selection.keys.length)} selected</div>
      <div className="flex flex-wrap items-center justify-center gap-1.5"><SelectionActions selection={selection} /></div>
    </div>
  );
}

/** The same for a list without a detail pane: a bar that floats over the end of the list. */
export function SelectionBar({ selection }: { selection: ListSelection }) {
  if (selection.keys.length === 0) return null;
  return (
    <div className="sticky bottom-4 z-10 flex justify-center px-4 pointer-events-none">
      <div className="pointer-events-auto flex items-center gap-1.5 pl-4 pr-2 py-2 rounded-xl border border-border bg-bg-content shadow-lg">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-xs font-medium mr-2 whitespace-nowrap">{selection.keys.length} selected</span>
          <SelectionActions selection={selection} />
        </div>
        <button type="button" onClick={selection.collapse} title="Clear selection" aria-label="Clear selection"
          className="p-1 ml-1 rounded text-muted hover:text-primary hover:bg-bg-hover transition-colors">
          <X size={14} />
        </button>
      </div>
    </div>
  );
}

/** Foot of a list: what it holds, or how much of it is selected, and Select all. */
export function SelectionFooter({ selection, children }: { selection: ListSelection; children: ReactNode }) {
  const count = selection.keys.length;
  return (
    <div className="flex items-center justify-between gap-3">
      <span>{count > 1 ? `${count} of ${countLabel(selection.kind, selection.total)} selected` : children}</span>
      {selection.enabled && selection.total > 1 && count < selection.total && (
        <button type="button" onClick={selection.selectAll} className="shrink-0 font-medium text-secondary hover:text-primary transition-colors">
          Select all
        </button>
      )}
    </div>
  );
}
