import type { RPCResult } from "./rpc";

/**
 * Save entries read from a file one after the other, in order. Returns the ones
 * that could not be saved and why the first of them failed, so that they can
 * stay on screen instead of getting lost.
 */
export async function saveParsed<T>(
  entries: T[],
  save: (entry: T) => Promise<Pick<RPCResult, "ok" | "error">>,
  nameOf: (entry: T) => string,
): Promise<{ failed: T[]; error: string | null }> {
  const failed: T[] = [];
  let error: string | null = null;
  for (const entry of entries) {
    const res = await save(entry);
    if (res.ok) continue;
    failed.push(entry);
    error ??= `${nameOf(entry)}: ${res.error || "Could not be saved."}`;
  }
  return { failed, error };
}

/**
 * Run `work` on the chosen entries that are not in `saving` yet, and keep them
 * there until it is done. So a second click saves nothing twice, while other
 * entries can still be accepted. Returns whether all of the chosen are done.
 */
export async function saveOnce<T>(
  chosen: T[],
  saving: Set<T>,
  work: (entries: T[]) => Promise<boolean>,
): Promise<boolean> {
  const entries = chosen.filter((entry) => !saving.has(entry));
  if (entries.length === 0) return false;
  entries.forEach((entry) => saving.add(entry));
  try {
    return (await work(entries)) && entries.length === chosen.length;
  } finally {
    entries.forEach((entry) => saving.delete(entry));
  }
}
