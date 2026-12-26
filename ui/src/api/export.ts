import { rpc } from "./rpc";
import { localDateIso } from "./entity";

/** The app's lists, as the core names them (tuttle/app/export/listings.py). */
export type ListKind =
  | "contacts" | "clients" | "contracts" | "projects" | "invoices"
  | "expenses" | "time_entries" | "tasks" | "timeline";

export type RowKey = string | number;

const NOUNS: Record<ListKind, [one: string, many: string]> = {
  contacts: ["contact", "contacts"],
  clients: ["client", "clients"],
  contracts: ["contract", "contracts"],
  projects: ["project", "projects"],
  invoices: ["invoice", "invoices"],
  expenses: ["expense", "expenses"],
  time_entries: ["time entry", "time entries"],
  tasks: ["task", "tasks"],
  timeline: ["event", "events"],
};

/** "1 invoice", "12 invoices". */
export function countLabel(kind: ListKind, count: number): string {
  return `${count} ${NOUNS[kind][count === 1 ? 0 : 1]}`;
}

export type ExportFormat = "xlsx" | "csv" | "pdf";

export const EXPORT_FORMATS: { id: ExportFormat; label: string; typeName: string }[] = [
  { id: "xlsx", label: "Excel", typeName: "Excel workbook" },
  { id: "csv", label: "CSV", typeName: "CSV file" },
  { id: "pdf", label: "PDF", typeName: "PDF document" },
];

/** What came of copying or exporting, for the status bar. */
export type Outcome = { ok: boolean; message: string };

/** Puts the rows on the clipboard as text. */
export async function copyRows(kind: ListKind, keys: RowKey[]): Promise<Outcome> {
  const res = await rpc<string>("export.as_text", { kind, keys });
  if (!res.ok) return { ok: false, message: res.error || "The selection could not be copied. Try again." };
  try {
    await navigator.clipboard.writeText(res.data);
  } catch {
    return { ok: false, message: "The clipboard is not available. Click into Tuttle's window and copy again." };
  }
  return { ok: true, message: `Copied ${countLabel(kind, keys.length)}` };
}

/** Saves the rows to a file the user chooses. Null if they cancel. */
export async function exportRows(kind: ListKind, keys: RowKey[], format: ExportFormat): Promise<Outcome | null> {
  const many = NOUNS[kind][1];
  const path = await window.tuttle.chooseSavePath({
    fileName: `${many[0].toUpperCase()}${many.slice(1)} ${localDateIso()}.${format}`,
    typeName: EXPORT_FORMATS.find((f) => f.id === format)!.typeName,
    extension: format,
  });
  if (!path) return null;
  const res = await rpc<string>("export.save", { kind, keys, file_format: format, path });
  if (!res.ok) return { ok: false, message: res.error || "The file could not be created. Try again." };
  return { ok: true, message: `Exported ${countLabel(kind, keys.length)} to ${path.split(/[\\/]/).pop()}` };
}
