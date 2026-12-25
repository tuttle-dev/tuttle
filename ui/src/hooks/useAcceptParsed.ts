import { useRef, type Dispatch, type SetStateAction } from "react";
import type { RPCResult } from "../api/rpc";
import { saveOnce, saveParsed } from "../api/saveParsed";

/**
 * Accept entries read from a file, one of them or all. Those that can't be
 * saved stay on their cards, with the reason shown. Clicking twice saves once.
 */
export function useAcceptParsed<T>({ entries, setEntries, save, nameOf, setError, reload, close }: {
  entries: T[];
  setEntries: Dispatch<SetStateAction<T[]>>;
  save: (entry: T) => Promise<RPCResult>;
  nameOf: (entry: T) => string;
  setError: (error: string | null) => void;
  reload: () => Promise<void>;
  /** Leaves the import, once all entries are saved. */
  close: () => void;
}) {
  const saving = useRef(new Set<T>());

  async function saveAll(chosen: T[]): Promise<boolean> {
    setError(null);
    const { failed, error } = await saveParsed(chosen, save, nameOf);
    setEntries((prev) => prev.filter((entry) => !chosen.includes(entry) || failed.includes(entry)));
    setError(error);
    await reload();
    return failed.length === 0;
  }

  const accept = (chosen: T[]) => saveOnce(chosen, saving.current, saveAll);

  return {
    accept: (entry: T) => accept([entry]),
    acceptAll: async () => { if (await accept(entries)) close(); },
  };
}
