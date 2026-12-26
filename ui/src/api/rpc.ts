declare global {
  interface Window {
    tuttle: {
      rpc: (method: string, params?: Record<string, unknown>) => Promise<unknown>;
      readFile: (filePath: string) => Promise<{ ok: boolean; data: string | null }>;
      /** The system's save dialog; null if the user cancels. */
      chooseSavePath: (options: { fileName: string; typeName: string; extension: string }) => Promise<string | null>;
      /** A native context menu at the cursor, `null` items as separators; the chosen id, or null if dismissed. */
      showContextMenu: (items: ({ id: string; label: string; accelerator?: string } | null)[]) => Promise<string | null>;
      platform: string;
      onUpdateAvailable: (cb: (info: { version: string }) => void) => () => void;
      onUpdateNotAvailable: (cb: (info: { version: string }) => void) => () => void;
      onUpdateDownloaded: (cb: (info: { version: string }) => void) => () => void;
      onUpdateError: (cb: (info: { message: string }) => void) => () => void;
      onUpdateProgress: (cb: (info: { version: string; percent: number }) => void) => () => void;
      /** Progress events pushed by the Python core during a long-running RPC call. */
      onRpcProgress: (cb: (event: { topic: string; [key: string]: unknown }) => void) => () => void;
      getUpdateState: () => Promise<
        | { status: "idle" }
        | { status: "downloading"; version: string; percent: number }
        | { status: "ready"; version: string }
      >;
      checkForUpdate: () => void;
      openExternal: (url: string) => void;
      quitAndInstall: () => void;
      /** Theme for native UI: menus, dialogs, window buttons. */
      setThemeSource: (source: "light" | "dark" | "system") => void;
      /** Colours of the window buttons drawn over the toolbar (Windows, Linux). */
      setTitleBarColors: (colors: { color: string; symbolColor: string }) => void;
    };
  }
}

export async function readFileAsDataURL(filePath: string, mimeType: string): Promise<string | null> {
  try {
    const result = await window.tuttle.readFile(filePath);
    if (result.ok && result.data) return `data:${mimeType};base64,${result.data}`;
    return null;
  } catch { return null; }
}

export interface RPCResult<T = unknown> {
  ok: boolean;
  data: T;
  error: string | null;
  warning: string | null;
}

export async function rpc<T = unknown>(
  method: string,
  params: Record<string, unknown> = {}
): Promise<RPCResult<T>> {
  console.log(`[rpc] → ${method}`, params);
  try {
    const result = (await window.tuttle.rpc(method, params)) as RPCResult<T>;
    console.log(`[rpc] ← ${method}`, result?.ok, result?.error);
    return result;
  } catch (err) {
    console.error(`[rpc] error in ${method}:`, err);
    return { ok: false, data: null as T, error: errorMessage(err), warning: null };
  }
}

/** The core's own message, without the wrapper Electron puts around an error thrown across IPC. */
export function errorMessage(err: unknown): string {
  const text = err instanceof Error ? err.message : String(err);
  return text.replace(/^Error invoking remote method '[^']*': /, "").replace(/^Error: /, "");
}
