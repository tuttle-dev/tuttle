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
