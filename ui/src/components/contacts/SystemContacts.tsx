import { useState } from "react";
import { BookUser, RefreshCw, Settings, Users } from "lucide-react";
import { rpc } from "../../api/rpc";

interface SystemLists {
  lists: { id: string; title: string; source: string }[];
  auth_status: string;
}

const BUTTON = "flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium text-primary bg-bg-card hover:bg-bg-hover transition-colors disabled:opacity-50";
const LIST_ROW = "w-full text-left px-3 py-2 text-xs hover:bg-bg-hover transition-colors flex items-center gap-2 border-b border-border-subtle last:border-0 disabled:opacity-50";

/** The lists of the Contacts app on a Mac, to import one of them. macOS asks for access on first use. */
export function SystemContacts({ onChoose, onError }: {
  /** Reads the chosen list; without an id, all contacts. Returns whether that worked. */
  onChoose: (listId: string | null) => Promise<boolean>;
  onError: (error: string | null) => void;
}) {
  const [found, setFound] = useState<SystemLists | null>(null);
  const [busy, setBusy] = useState(false);

  async function connect() {
    setBusy(true);
    onError(null);
    const res = await rpc<SystemLists>("contacts.list_system_lists");
    setFound(res.ok ? res.data : null);
    if (!res.ok) onError(res.error || "Your contacts could not be read.");
    setBusy(false);
  }

  async function choose(listId: string | null) {
    setBusy(true);
    if (!(await onChoose(listId))) {
      // The list may be gone, or the access: show what there is now.
      const res = await rpc<SystemLists>("contacts.list_system_lists");
      if (res.ok) setFound(res.data);
    }
    setBusy(false);
  }

  return (
    <div className="rounded-xl border-2 border-border-subtle p-4 space-y-3">
      <div className="flex items-center gap-3">
        <BookUser size={22} strokeWidth={1.5} className="text-accent" />
        <p className="text-sm font-medium flex-1">Contacts app</p>
        {!found && <button onClick={connect} disabled={busy} className={BUTTON}>{busy ? "Connecting…" : "Connect"}</button>}
      </div>

      {found && found.auth_status !== "full_access" && (
        <div className="flex items-center gap-2">
          <p className="text-xs text-secondary flex-1">Access to your contacts must be allowed in System Settings.</p>
          <button onClick={() => rpc("contacts.open_system_settings")} className={BUTTON}><Settings size={12} /> Open Settings</button>
          <button onClick={connect} disabled={busy} className={BUTTON}><RefreshCw size={12} /> Retry</button>
        </div>
      )}

      {found?.auth_status === "full_access" && (
        <div className="max-h-60 overflow-y-auto rounded-lg border border-border-subtle">
          <button onClick={() => choose(null)} disabled={busy} className={LIST_ROW}>
            <Users size={12} className="text-secondary shrink-0" />
            <span className="text-primary">All Contacts</span>
          </button>
          {found.lists.map((list) => (
            <button key={list.id} onClick={() => choose(list.id)} disabled={busy} className={LIST_ROW}>
              <Users size={12} className="text-secondary shrink-0" />
              <span className="truncate text-primary">{list.title}</span>
              {list.source && <span className="text-[10px] text-muted ml-auto shrink-0">{list.source}</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
