import { useEffect, useState, useCallback, useMemo } from "react";
import {
  AlertTriangle, Calendar, CalendarClock, CalendarPlus, Check, ChevronLeft, ChevronRight, Clock,
  Hourglass, MonitorSmartphone, Pause, Pencil, Play, Plus, RefreshCw, Settings, Square, Timer,
  Trash2, Unplug, Upload, X,
} from "lucide-react";
import { rpc } from "../../api/rpc";
import { localDateIso, parseLocalDate } from "../../api/entity";
import { Toolbar, ToolbarButtonSecondary } from "../shared/ToolbarButtons";
import { LoadError, LoadingState } from "../shared/LoadStates";
import { SelectableList, SelectionBar, useRow } from "../shared/SelectableList";
import { useListSelection } from "../../hooks/useListSelection";
import { useStatusBar } from "../shared/status-bar-context";
import { useNavigation } from "../shared/NavigationContext";
import { Dialog, DialogHeader, DialogBody } from "../shared/Dialog";
import { useTimer } from "./timer-context";
import { formatElapsed, formatHours, parseDuration } from "./format";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

type TimeEvent = {
  key: string;
  begin: string;
  end: string | null;
  duration_hours: number;
  title: string;
  tag: string;
  description: string;
  all_day: boolean;
  date: string;
  is_future: boolean;
  source: string;
  entry_id: number | null;
  duration_only: boolean;
};

type DayMarker = { tag: string; source: string };

type DayInfo = { date: string; hours: number; all_day_count?: number; markers: DayMarker[]; count: number };

type ProjectHours = { tag: string; title: string; hours: number; event_count: number };

type CalendarData = {
  year: number;
  month: number;
  first_weekday: number;
  days_in_month: number;
  events: TimeEvent[];
  projects: ProjectHours[];
  days: Record<string, DayInfo>;
  summary: { total_events: number; total_hours: number; planned_hours: number; planned_events: number };
};

type SystemCalendar = { id: string; title: string; source: string };

type CalendarSource = "ics" | "system" | null;

type SystemCalendarResult = {
  calendars: SystemCalendar[];
  auth_status: string;
};

type ImportResult = { imported_count: number };

type ProjectTag = { tag: string; title: string; id: number };

type EntryValues = { tag: string; title: string; start: string; end: string; duration: string };

// ---------------------------------------------------------------------------
// Stable project colors
// ---------------------------------------------------------------------------

const PROJECT_COLORS = [
  "#3a78c9", "#2f9a5c", "#c49a12", "#8b5cc9",
  "#d97b2a", "#c94a62", "#2f9bb3", "#9a7a52",
];

function tagColor(tag: string, allTags: string[]): string {
  const idx = allTags.indexOf(tag);
  return PROJECT_COLORS[idx >= 0 ? idx % PROJECT_COLORS.length : 0];
}

// Logged in Tuttle: the full project color. Imported from a calendar: a light
// shade of it. Planned (future) entries get a dashed outline.
function dotStyle(color: string, imported: boolean, planned: boolean): React.CSSProperties {
  return {
    backgroundColor: imported ? `${color}4D` : color,
    border: `1.5px ${planned ? "dashed" : "solid"} ${color}`,
    opacity: planned ? 0.6 : 1,
  };
}

const LEGEND_COLOR = "#8E8E93";

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];

const inputCls =
  "px-2 py-1 rounded-md bg-bg-content border border-border-subtle text-xs text-primary placeholder:text-muted outline-none focus:border-accent";

// ---------------------------------------------------------------------------
// Main component
// ---------------------------------------------------------------------------

export function TimeTrackingView() {
  const [calData, setCalData] = useState<CalendarData | null>(null);
  const { navigate, filter: navFilter } = useNavigation();
  // A day to open (YYYY-MM-DD) comes with navigation, as from the tour.
  const [year, setYear] = useState(() => navFilter.day ? Number(navFilter.day.slice(0, 4)) : new Date().getFullYear());
  const [month, setMonth] = useState(() => navFilter.day ? Number(navFilter.day.slice(5, 7)) : new Date().getMonth() + 1);
  const [selectedDay, setSelectedDay] = useState<string | null>(navFilter.day ?? null);
  const [filterTag, setFilterTag] = useState<string | null>(null);
  const [monthProjects, setMonthProjects] = useState<ProjectHours[]>([]);
  const [projectTags, setProjectTags] = useState<ProjectTag[]>([]);
  const [restoringSource, setRestoringSource] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);

  const [calendarSource, setCalendarSource] = useState<CalendarSource>(null);
  const [connectionLost, setConnectionLost] = useState(false);
  const [showSourceDialog, setShowSourceDialog] = useState(false);
  const [importing, setImporting] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [systemCals, setSystemCals] = useState<SystemCalendar[] | null>(null);
  const [sysCalAuthStatus, setSysCalAuthStatus] = useState<string | null>(null);
  const [sysCalLoading, setSysCalLoading] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);

  const timer = useTimer();
  const { showMessage } = useStatusBar();
  const isMac = typeof window !== "undefined" && window.tuttle?.platform === "darwin";
  const closeSourceDialog = () => { setShowSourceDialog(false); setImportError(null); };

  const loadData = useCallback(async () => {
    // While filtered, the projects panel still lists every project of the month.
    const [res, unfiltered] = await Promise.all([
      rpc<CalendarData>("timetracking.get_calendar_data", { year, month, project_tag: filterTag }),
      filterTag ? rpc<CalendarData>("timetracking.get_calendar_data", { year, month }) : null,
    ]);
    setLoadFailed(!res.ok || (unfiltered !== null && !unfiltered.ok));
    if (res.ok && res.data) {
      setCalData(res.data);
      setMonthProjects((unfiltered?.ok && unfiltered.data ? unfiltered.data : res.data).projects);
    }
  }, [year, month, filterTag]);

  // Until this succeeds the calendar source is unknown, so the toolbar shows no calendar actions.
  const restoreSource = useCallback(async () => {
    const cfg = await rpc<{ source_type: string; has_data: boolean }>("timetracking.get_source_config");
    const tags = await rpc<ProjectTag[]>("timetracking.get_project_tags");
    if (!cfg.ok || !tags.ok) { setLoadFailed(true); return; }
    if (cfg.data?.source_type) {
      if (cfg.data.has_data) setCalendarSource(cfg.data.source_type as CalendarSource);
      else setConnectionLost(true);
    }
    if (tags.data) setProjectTags(tags.data);
    setRestoringSource(false);
  }, []);

  useEffect(() => { restoreSource(); }, [restoreSource]);

  function retryLoad() {
    setLoadFailed(false);
    if (restoringSource) restoreSource();
    else loadData();
  }

  useEffect(() => {
    if (!restoringSource) loadData();
  }, [restoringSource, loadData, timer.entryVersion]);

  // ── Navigation ──────────────────────────────────────────────────────────

  function prevMonth() {
    if (month === 1) { setMonth(12); setYear((y) => y - 1); }
    else setMonth((m) => m - 1);
    setSelectedDay(null);
  }
  function nextMonth() {
    if (month === 12) { setMonth(1); setYear((y) => y + 1); }
    else setMonth((m) => m + 1);
    setSelectedDay(null);
  }
  function goToday() {
    const now = new Date();
    setYear(now.getFullYear());
    setMonth(now.getMonth() + 1);
    setSelectedDay(null);
  }

  // ── Calendar import ─────────────────────────────────────────────────────

  // A problem with an import shows in the import dialog while it is open.
  function reportImportProblem(text: string) {
    if (showSourceDialog) setImportError(text);
    else showMessage(text, { type: "error" });
  }

  async function handleDrop(e: React.DragEvent) {
    e.preventDefault();
    setDragOver(false);
    const files = e.dataTransfer.files;
    if (!files.length) return;
    setImporting(true);
    setImportError(null);
    let imported = 0;
    const problems: string[] = [];
    for (const file of Array.from(files)) {
      if (!file.name.endsWith(".ics")) {
        problems.push(`${file.name} is not an .ics calendar file.`);
        continue;
      }
      const buffer = await file.arrayBuffer();
      const bytes = new Uint8Array(buffer);
      let binary = "";
      for (let i = 0; i < bytes.length; i += 8192) {
        binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
      }
      const res = await rpc<ImportResult>("timetracking.import_ics", { content: btoa(binary), name: file.name });
      if (!res.ok) problems.push(res.error || `${file.name} could not be imported.`);
      else if (!res.data?.imported_count) problems.push(`${file.name} has no events to import.`);
      else {
        imported += res.data.imported_count;
        if (res.warning) problems.push(res.warning);
      }
    }
    setImporting(false);
    const problem = problems.join(" ");
    if (!imported) {
      if (problem) reportImportProblem(problem);
      return;
    }
    setCalendarSource("ics");
    setConnectionLost(false);
    setShowSourceDialog(false);
    if (problem) showMessage(problem, { type: "error" });
    loadData();
  }

  async function loadSystemCalendars() {
    setSysCalLoading(true);
    setImportError(null);
    const res = await rpc<SystemCalendarResult>("timetracking.list_system_calendars");
    if (res.ok && res.data) {
      setSystemCals(res.data.calendars);
      setSysCalAuthStatus(res.data.auth_status);
    } else {
      setSystemCals(null);
      setImportError(res.error || "Your calendars could not be listed.");
    }
    setSysCalLoading(false);
  }

  async function openCalendarSettings() {
    await rpc("timetracking.list_system_calendars", { open_settings: true });
  }

  async function importSystemCalendar(calId: string) {
    setImporting(true);
    setImportError(null);
    const res = await rpc<ImportResult>("timetracking.import_system_calendar", { calendar_id: calId });
    setImporting(false);
    if (!res.ok || !res.data?.imported_count) {
      setImportError(res.ok ? "This calendar has no events to import." : res.error || "The calendar could not be imported.");
      return;
    }
    setSystemCals(null);
    setCalendarSource("system");
    setConnectionLost(false);
    setShowSourceDialog(false);
    if (res.warning) showMessage(res.warning, { type: "error" });
    loadData();
  }

  async function syncCalendar() {
    setSyncing(true);
    const res = await rpc("timetracking.sync");
    const problem = res.ok ? res.warning : res.error || "The calendar could not be synced.";
    if (problem) showMessage(problem, { type: "error" });
    await loadData();
    setSyncing(false);
  }

  async function disconnectCalendar() {
    await rpc("timetracking.clear");
    setCalendarSource(null);
    setConnectionLost(false);
    setSystemCals(null);
    setFilterTag(null);
    loadData();
  }

  // ── Derived data ────────────────────────────────────────────────────────

  const knownTagSet = useMemo(() => new Set(projectTags.map((p) => p.tag)), [projectTags]);

  const unmatchedEvents = useMemo(() => {
    if (!calData) return [];
    return calData.events.filter((ev) => !ev.tag || !knownTagSet.has(ev.tag));
  }, [calData, knownTagSet]);

  // Keep the filtered project listed even in a month without its entries, so it can be cleared.
  const panelProjects = useMemo(() => {
    const matched = monthProjects.filter((p) => p.tag && knownTagSet.has(p.tag));
    if (!filterTag || matched.some((p) => p.tag === filterTag)) return matched;
    const title = projectTags.find((p) => p.tag === filterTag)?.title ?? filterTag;
    return [...matched, { tag: filterTag, title, hours: 0, event_count: 0 }];
  }, [monthProjects, filterTag, projectTags, knownTagSet]);

  const allTags = useMemo(() => panelProjects.map((p) => p.tag), [panelProjects]);

  // The selected day's entries, or the whole month's while no day is selected.
  const listedEvents = useMemo(() => {
    if (!calData) return [];
    return calData.events
      .filter((ev) => !selectedDay || ev.date === selectedDay)
      .sort((a, b) => a.begin.localeCompare(b.begin));
  }, [selectedDay, calData]);

  const showPanel = panelProjects.length > 0 || (!!calData && calData.summary.total_events > 0);
  const defaultTag = timer.state.tag || projectTags[0]?.tag || "";

  // ── Render ──────────────────────────────────────────────────────────────

  return (
    <div className="flex flex-col h-full">
      <Toolbar title="Time Tracking"
        actions={restoringSource ? undefined : calendarSource ? (
          <>
            <ToolbarButtonSecondary
              icon={<RefreshCw size={13} className={syncing ? "animate-spin" : ""} />}
              label={syncing ? "Syncing…" : "Sync"}
              onClick={syncCalendar} />
            <ToolbarButtonSecondary
              icon={<Unplug size={13} />}
              label="Disconnect calendar"
              onClick={disconnectCalendar} />
          </>
        ) : (
          <ToolbarButtonSecondary
            icon={<CalendarPlus size={13} />}
            label="Import calendar"
            onClick={() => setShowSourceDialog(true)} />
        )}
      />

      {loadFailed ? (
        <LoadError what="your time entries" onRetry={retryLoad} />
      ) : !calData ? (
        <LoadingState />
      ) : (<>
      <TimerBar projectTags={projectTags} onCreateProject={() => navigate("projects", {})} onLogged={loadData} />

      {connectionLost && !calendarSource && (
        <div className="mx-5 mt-3 flex items-center gap-2 rounded-lg bg-status-warning/10 border border-status-warning/30 px-3 py-2 text-xs text-status-warning">
          <AlertTriangle size={13} className="shrink-0" />
          <span className="flex-1">Your calendar connection could not be restored.</span>
          <button onClick={() => setShowSourceDialog(true)} className="font-medium hover:underline">Reconnect</button>
        </div>
      )}

      <div className="flex flex-1 overflow-hidden">
        <div className="flex-1 flex flex-col overflow-y-auto">
          {calendarSource === "ics" && (
            <div
              className={`mx-5 mt-4 flex items-center gap-3 rounded-lg border border-dashed p-2.5 transition-colors ${dragOver ? "border-accent bg-accent/10" : "border-border-subtle"}`}
              onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
              onDragLeave={() => setDragOver(false)}
              onDrop={handleDrop}
            >
              <Upload size={16} className="text-secondary shrink-0" />
              <span className="text-xs font-medium text-primary">
                Drop <code className="font-semibold text-primary">.ics</code> file to import more events
              </span>
              {importing && <span className="text-xs text-secondary animate-pulse">Importing…</span>}
            </div>
          )}

          <div className="px-5 pt-4 pb-4">
            <div className="flex items-center gap-3 mb-4">
              <button onClick={prevMonth} className="p-1.5 rounded-md hover:bg-bg-hover text-primary"><ChevronLeft size={18} /></button>
              <h3 className="text-base font-bold min-w-[160px] text-center text-primary">
                {MONTH_NAMES[month - 1]} {year}
              </h3>
              <button onClick={nextMonth} className="p-1.5 rounded-md hover:bg-bg-hover text-primary"><ChevronRight size={18} /></button>
              <button onClick={goToday} className="text-xs font-medium text-secondary hover:text-primary hover:underline">Today</button>
            </div>

            <MonthGrid
              calData={calData}
              allTags={allTags}
              selectedDay={selectedDay}
              onSelectDay={setSelectedDay}
            />
          </div>

          {(selectedDay || listedEvents.length > 0) && (
            <EntryList
              key={selectedDay ?? `${calData.year}-${calData.month}`}
              day={selectedDay}
              heading={selectedDay ? formatLongDate(selectedDay) : `${MONTH_NAMES[calData.month - 1]} ${calData.year}`}
              events={listedEvents}
              allTags={allTags}
              projectTags={projectTags}
              defaultTag={defaultTag}
              onClose={() => setSelectedDay(null)}
              onDataChanged={loadData}
            />
          )}
        </div>

        {showPanel && (
          <div className="w-60 shrink-0 border-l border-border-subtle overflow-y-auto p-4 space-y-4">
            <div>
              <div className="text-[11px] font-bold uppercase tracking-wider text-primary mb-2">Projects</div>
              <div className="-mx-2 space-y-1">
                {panelProjects.map((p) => {
                  const selected = p.tag === filterTag;
                  return (
                    <button key={p.tag} onClick={() => setFilterTag(selected ? null : p.tag)} aria-pressed={selected}
                      className={`block w-full text-left rounded-lg px-2 py-1.5 space-y-1 transition-colors ${selected ? "bg-bg-selected" : "hover:bg-bg-hover"}`}>
                      <div className="flex items-center gap-2">
                        <div className="w-3 h-3 rounded-full shrink-0" style={{ backgroundColor: tagColor(p.tag, allTags) }} />
                        <div className="min-w-0">
                          <div className="text-[13px] font-semibold truncate text-primary">{p.title || p.tag}</div>
                          {p.title && p.title !== p.tag && (
                            <div className="text-[11px] text-tertiary truncate">{p.tag}</div>
                          )}
                        </div>
                      </div>
                      <div className="flex items-center gap-2 ml-5">
                        <span className="text-xs tabular-nums font-medium text-primary">{formatHours(p.hours)}</span>
                        <span className="text-[11px] text-secondary">{p.event_count} {p.event_count === 1 ? "entry" : "entries"}</span>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>

            {unmatchedEvents.length > 0 && (
              <div className="border-t border-border-subtle pt-3">
                <div className="flex items-center gap-1.5 mb-2">
                  <AlertTriangle size={11} className="text-status-warning" />
                  <div className="text-[11px] font-bold uppercase tracking-wider text-status-warning">Needs attention</div>
                </div>
                <div className="-mx-2 space-y-0.5 max-h-60 overflow-y-auto">
                  {unmatchedEvents.map((ev, i) => (
                    <button key={`${ev.begin}-${i}`} onClick={() => setSelectedDay(ev.date)}
                      className={`block w-full text-left rounded-lg px-2 py-1.5 transition-colors ${ev.date === selectedDay ? "bg-bg-selected" : "hover:bg-bg-hover"}`}>
                      <div className="text-[12px] font-medium truncate text-primary">{ev.title || "No title"}</div>
                      <div className="flex items-center gap-1.5 mt-0.5 text-[11px] flex-wrap">
                        <span className="text-secondary tabular-nums">{formatShortDateTime(ev.begin, ev.all_day)}</span>
                        <span className="text-muted">·</span>
                        <span className="text-secondary tabular-nums">{formatHours(ev.duration_hours)}</span>
                        <span className={`px-1 rounded-sm ${ev.tag ? "bg-status-warning/15 text-status-warning font-medium" : "text-muted italic"}`}>
                          {ev.tag || "no tag"}
                        </span>
                      </div>
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="border-t border-border-subtle pt-3">
              <div className="text-[11px] font-bold uppercase tracking-wider text-primary mb-1">Total</div>
              <div className="text-xl font-bold tabular-nums text-primary">{formatHours(calData.summary.total_hours)}</div>
              <div className="text-xs text-secondary">{calData.summary.total_events} {calData.summary.total_events === 1 ? "entry" : "entries"}</div>
              {calData.summary.planned_hours > 0 && (
                <div className="text-xs text-status-info mt-1">
                  {formatHours(calData.summary.planned_hours)} planned
                </div>
              )}
            </div>
          </div>
        )}
      </div>
      </>)}

      {showSourceDialog && (
        <Dialog onClose={closeSourceDialog} width="w-[680px]">
          <DialogHeader className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-primary">Import from calendar</h2>
            <button onClick={closeSourceDialog} className="p-1 rounded text-muted hover:text-primary hover:bg-bg-hover transition-colors">
              <X size={16} />
            </button>
          </DialogHeader>
          <DialogBody className="px-5 py-5">
            <SourceChooser
              dragOver={dragOver}
              importing={importing}
              isMac={isMac}
              systemCals={systemCals}
              sysCalAuthStatus={sysCalAuthStatus}
              sysCalLoading={sysCalLoading}
              connectionLost={connectionLost}
              importError={importError}
              onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
              onDragLeave={() => setDragOver(false)}
              onDrop={handleDrop}
              onLoadSystemCals={loadSystemCalendars}
              onImportSystemCal={importSystemCalendar}
              onOpenSettings={openCalendarSettings}
            />
          </DialogBody>
        </Dialog>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Timer bar — the one control for tracking time: run a timer, or log a
// duration or a time slot after the fact
// ---------------------------------------------------------------------------

type BarMode = "timer" | "duration" | "slot";

const BAR_MODES: { mode: BarMode; icon: typeof Clock; label: string }[] = [
  { mode: "timer", icon: Timer, label: "Timer" },
  { mode: "duration", icon: Hourglass, label: "Log a duration" },
  { mode: "slot", icon: CalendarClock, label: "Log a time slot" },
];

const BAR_MODE_KEY = "tuttle-timetracking-bar-mode";
const MAX_DAY_MINUTES = 24 * 60;

function loadBarMode(): BarMode {
  try {
    const saved = localStorage.getItem(BAR_MODE_KEY);
    return saved === "duration" || saved === "slot" ? saved : "timer";
  } catch { return "timer"; }
}

const barInputBase =
  "px-2 py-1 rounded-md bg-bg-content border text-sm text-primary placeholder:text-muted outline-none focus:border-accent disabled:opacity-50";
const barInputCls = `${barInputBase} border-border-subtle`;

function TimerBar({ projectTags, onCreateProject, onLogged }: {
  projectTags: ProjectTag[]; onCreateProject: () => void; onLogged: () => void;
}) {
  const timer = useTimer();
  const { showMessage } = useStatusBar();
  const { status, elapsed, tag, title } = timer.state;
  const idle = status === "idle";
  const running = status === "running";
  const pending = status === "pending";
  const noProjects = projectTags.length === 0;

  const [savedMode, setSavedMode] = useState<BarMode>(loadBarMode);
  const mode = idle ? savedMode : "timer";
  const [date, setDate] = useState(localDateIso);
  const [duration, setDuration] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [logging, setLogging] = useState(false);

  const minutes = mode === "duration" ? parseDuration(duration) : slotMinutes(start, end);
  const durationUnreadable = duration.trim() !== "" && parseDuration(duration) == null;
  const canLog = !!tag && !!date && !logging && minutes != null && minutes > 0 && minutes <= MAX_DAY_MINUTES;

  function chooseMode(next: BarMode) {
    setSavedMode(next);
    try { localStorage.setItem(BAR_MODE_KEY, next); } catch { /* remembering the mode is a convenience */ }
  }

  async function logEntry() {
    if (!canLog || minutes == null) return;
    setLogging(true);
    const when = mode === "duration" ? { duration_minutes: minutes } : { start_time: start, end_time: end };
    const res = await rpc("timetracking.add_manual_entry", { tag, title: title || null, date, ...when });
    setLogging(false);
    if (!res.ok) {
      showMessage(res.error || "The entry could not be logged.", { type: "error" });
      return;
    }
    showMessage(`Logged ${formatHours(minutes / 60)} on ${tag}`, { type: "success" });
    timer.update({ title: "" }, false);
    setDuration("");
    if (mode === "slot") { setStart(end); setEnd(""); }
    onLogged();
  }

  function submitOnEnter(e: React.KeyboardEvent) {
    if (e.key !== "Enter" || noProjects) return;
    if (mode === "timer") { if (idle) timer.start(); }
    else logEntry();
  }

  const roundBtn = "w-9 h-9 rounded-full flex items-center justify-center text-on-fill transition-opacity shrink-0 disabled:opacity-40 disabled:cursor-not-allowed hover:opacity-90";

  return (
    <div data-tour="time-entry" className={`mx-5 mt-4 rounded-xl border bg-bg-card shadow-sm transition-colors ${running ? "border-status-success/40" : pending ? "border-accent/40" : "border-border-subtle"}`}>
      <div className="flex items-center gap-3 px-4 py-2.5">
        {running
          ? <span className="w-2.5 h-2.5 rounded-full bg-status-success animate-pulse shrink-0" />
          : pending
            ? <Pause size={15} className="text-accent shrink-0" />
            : (
              <div className="flex items-center rounded-lg bg-bg-content border border-border-subtle p-0.5 shrink-0" role="radiogroup">
                {BAR_MODES.map(({ mode: m, icon: Icon, label }) => (
                  <button key={m} onClick={() => chooseMode(m)} title={label} aria-label={label}
                    role="radio" aria-checked={mode === m}
                    className={`w-7 h-7 rounded-md flex items-center justify-center transition-colors ${mode === m ? "bg-bg-card text-primary shadow-sm" : "text-muted hover:text-secondary"}`}>
                    <Icon size={14} strokeWidth={1.8} />
                  </button>
                ))}
              </div>
            )}
        <input
          type="text"
          value={title}
          onChange={(e) => timer.update({ title: e.target.value }, false)}
          onBlur={(e) => timer.update({ title: e.target.value })}
          onKeyDown={submitOnEnter}
          placeholder={mode === "timer" ? "What are you working on?" : "What did you work on?"}
          className="flex-1 min-w-[80px] bg-transparent text-sm text-primary placeholder:text-muted outline-none"
        />
        {/* One line at the minimum window width: the title gives way first, then the project select. */}
        <div className="flex items-center gap-3 ml-auto min-w-0">
          <select
            value={tag}
            onChange={(e) => timer.update({ tag: e.target.value })}
            disabled={noProjects}
            className={`min-w-0 max-w-[200px] px-2 py-1 rounded-md bg-bg-content border text-sm text-primary outline-none disabled:opacity-50 ${pending && !tag ? "border-accent ring-2 ring-accent/30" : "border-border-subtle"}`}
          >
            <option value="">{noProjects ? "No projects yet" : mode === "timer" ? "No project" : "Choose project"}</option>
            {projectTags.map((p) => (
              <option key={p.tag} value={p.tag}>{p.title}</option>
            ))}
          </select>

          {mode === "timer" ? (
            <span className={`tabular-nums text-lg font-semibold min-w-[92px] text-right ${idle ? "text-tertiary" : "text-primary"}`}>
              {formatElapsed(elapsed)}
            </span>
          ) : (
            <div className="flex items-center gap-1.5 shrink-0">
              <input type="date" value={date} onChange={(e) => setDate(e.target.value)} disabled={noProjects}
                title="Day" className={barInputCls} />
              {mode === "duration" ? (
                <input
                  type="text"
                  value={duration}
                  onChange={(e) => setDuration(e.target.value)}
                  onBlur={() => { const m = parseDuration(duration); if (m) setDuration(formatHours(m / 60)); }}
                  onKeyDown={submitOnEnter}
                  disabled={noProjects}
                  placeholder="e.g. 1h 30m"
                  title="Duration"
                  className={`${barInputBase} w-[104px] tabular-nums ${durationUnreadable ? "border-status-danger" : "border-border-subtle"}`}
                />
              ) : (
                <>
                  <input type="time" value={start} onChange={(e) => setStart(e.target.value)} onKeyDown={submitOnEnter}
                    disabled={noProjects} title="From" className={barInputCls} />
                  <span className="text-xs text-muted">–</span>
                  <input type="time" value={end} onChange={(e) => setEnd(e.target.value)} onKeyDown={submitOnEnter}
                    disabled={noProjects} title="To" className={barInputCls} />
                </>
              )}
            </div>
          )}

          {mode !== "timer" && (
            <button onClick={logEntry} disabled={!canLog} title="Log entry" className={`${roundBtn} bg-accent`}>
              <Plus size={18} />
            </button>
          )}
          {mode === "timer" && idle && (
            <button onClick={() => timer.start()} disabled={noProjects} title="Start timer" className={`${roundBtn} bg-accent`}>
              <Play size={14} fill="currentColor" className="ml-0.5" />
            </button>
          )}
          {running && (
            <button onClick={() => timer.stop()} title="Stop timer" className={`${roundBtn} bg-status-danger`}>
              <Square size={12} fill="currentColor" />
            </button>
          )}
          {pending && (
            <button onClick={() => timer.save()} disabled={!tag} title="Save entry" className={`${roundBtn} bg-accent`}>
              <Check size={16} />
            </button>
          )}
          {!idle && (
            <button onClick={() => timer.discard()} title="Discard timer"
              className="p-1 rounded text-muted hover:text-status-danger hover:bg-bg-hover transition-colors shrink-0">
              <X size={14} />
            </button>
          )}
        </div>
      </div>
      {pending && (
        <div className="flex items-center gap-3 px-4 pb-2.5 text-xs">
          <span className="text-accent">
            {tag ? "Save this entry, or resume the timer." : "Choose a project to save this entry."}
          </span>
          <button onClick={timer.resume} className="text-secondary hover:text-primary hover:underline">Resume</button>
        </div>
      )}
      {noProjects && idle && (
        <div className="px-4 pb-2.5 text-xs text-secondary">
          Time is tracked per project.{" "}
          <button onClick={onCreateProject} className="text-accent hover:underline">Create a project</button>
          {" "}to track time.
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Source chooser — ICS file or system calendar (shown in a dialog)
// ---------------------------------------------------------------------------

function SourceChooser({
  dragOver, importing, isMac, systemCals, sysCalAuthStatus, sysCalLoading,
  connectionLost, importError,
  onDragOver, onDragLeave, onDrop, onLoadSystemCals, onImportSystemCal, onOpenSettings,
}: {
  dragOver: boolean; importing: boolean; isMac: boolean;
  systemCals: SystemCalendar[] | null; sysCalAuthStatus: string | null;
  sysCalLoading: boolean;
  connectionLost: boolean;
  importError: string | null;
  onDragOver: (e: React.DragEvent) => void;
  onDragLeave: () => void;
  onDrop: (e: React.DragEvent) => void;
  onLoadSystemCals: () => void;
  onImportSystemCal: (id: string) => void;
  onOpenSettings: () => void;
}) {
  const needsPermission = sysCalAuthStatus != null
    && sysCalAuthStatus !== "authorized"
    && sysCalAuthStatus !== "full_access";

  return (
    <div className="flex flex-col items-center gap-5">
      {(importError || connectionLost) && (
        <div className="px-4 py-2.5 rounded-lg bg-status-warning/10 border border-status-warning/30 text-xs text-status-warning max-w-sm text-center leading-relaxed">
          {importError ?? "Your calendar connection could not be restored. Please reconnect below."}
        </div>
      )}
      <p className="max-w-md text-center text-xs text-tertiary leading-relaxed">
        Tuttle reads your calendar events and matches them to projects using hashtags in the event title
        (e.g. <code className="font-semibold text-primary">#myproject</code>).
      </p>

      <div className="flex gap-4 w-full">
        {/* Option A: ICS file */}
        <div
          className={`flex-1 flex flex-col items-center gap-3 rounded-xl border-2 border-dashed p-8 transition-colors cursor-default ${dragOver ? "border-accent bg-accent/10" : "border-border-subtle hover:border-secondary"}`}
          onDragOver={onDragOver}
          onDragLeave={onDragLeave}
          onDrop={onDrop}
        >
          <div className="w-12 h-12 rounded-2xl bg-bg-card flex items-center justify-center">
            <Upload size={22} strokeWidth={1.5} className="text-primary" />
          </div>
          <div className="text-center">
            <h4 className="text-sm font-semibold mb-1 text-primary">ICS File Import</h4>
            <p className="text-xs text-secondary leading-relaxed">
              Drag and drop a <code className="font-medium text-primary">.ics</code> calendar export file here.
            </p>
          </div>
          {importing && (
            <div className="flex items-center gap-2 text-secondary text-sm">
              <div className="w-4 h-4 border-2 border-secondary border-t-transparent rounded-full animate-spin" />
              Importing…
            </div>
          )}
        </div>

        {/* Option B: System Calendar */}
        {isMac ? (
          <div className="flex-1 flex flex-col items-center gap-3 rounded-xl border-2 border-border-subtle p-8 transition-colors">
            <div className="w-12 h-12 rounded-2xl bg-bg-card flex items-center justify-center">
              <MonitorSmartphone size={22} strokeWidth={1.5} className="text-primary" />
            </div>
            <div className="text-center">
              <h4 className="text-sm font-semibold mb-1 text-primary">System Calendar</h4>
              <p className="text-xs text-secondary leading-relaxed">
                Connect directly to your system calendar.
              </p>
            </div>

            {systemCals && needsPermission && (
              <div className="text-center space-y-2">
                <p className="text-xs text-secondary">
                  Calendar access must be granted in System Settings.
                </p>
                <div className="flex gap-2 justify-center">
                  <button onClick={onOpenSettings}
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium text-primary bg-bg-card hover:bg-bg-hover transition-colors">
                    <Settings size={12} />
                    Open Settings
                  </button>
                  <button onClick={onLoadSystemCals}
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium text-primary bg-bg-card hover:bg-bg-hover transition-colors">
                    <RefreshCw size={12} />
                    Retry
                  </button>
                </div>
              </div>
            )}

            {systemCals && !needsPermission && systemCals.length > 0 && (
              <div className="w-full max-h-40 overflow-y-auto rounded-lg border border-border-subtle">
                {systemCals.map((cal) => (
                  <button key={cal.id} onClick={() => onImportSystemCal(cal.id)}
                    className="w-full text-left px-3 py-2 text-xs hover:bg-bg-hover transition-colors flex items-center gap-2 border-b border-border-subtle last:border-0">
                    <Calendar size={12} className="text-secondary shrink-0" />
                    <span className="truncate text-primary">{cal.title}</span>
                    {cal.source && <span className="text-[10px] text-muted ml-auto shrink-0">{cal.source}</span>}
                  </button>
                ))}
              </div>
            )}

            {!systemCals && (
              <button onClick={onLoadSystemCals} disabled={sysCalLoading}
                className="px-4 py-2 rounded-lg border border-border-subtle text-xs font-medium text-secondary hover:bg-bg-hover hover:text-primary transition-colors">
                {sysCalLoading ? "Loading…" : "Connect"}
              </button>
            )}
          </div>
        ) : (
          <div className="flex-1 flex flex-col items-center gap-3 rounded-xl border-2 border-border-subtle border-dashed p-8 opacity-60">
            <div className="w-12 h-12 rounded-2xl bg-bg-card flex items-center justify-center">
              <MonitorSmartphone size={22} strokeWidth={1.5} className="text-tertiary" />
            </div>
            <div className="text-center">
              <h4 className="text-sm font-semibold mb-1 text-tertiary">System Calendar</h4>
              <p className="text-xs text-tertiary leading-relaxed">
                Not yet available on this platform.
              </p>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Month Grid
// ---------------------------------------------------------------------------

function MonthGrid({
  calData, allTags, selectedDay, onSelectDay,
}: {
  calData: CalendarData; allTags: string[];
  selectedDay: string | null; onSelectDay: (d: string) => void;
}) {
  const { year, month, first_weekday, days_in_month, days } = calData;
  const todayStr = localDateIso();

  const markerOrder = (mk: DayMarker) => allTags.indexOf(mk.tag) * 2 + (mk.source === "manual" ? 0 : 1);
  const hasLogged = calData.events.some((ev) => ev.source === "manual");
  const hasImported = calData.events.some((ev) => ev.source !== "manual");
  const hasPlanned = calData.events.some((ev) => ev.is_future);
  const legend = [
    hasLogged && { label: "Logged in Tuttle", style: dotStyle(LEGEND_COLOR, false, false) },
    hasImported && { label: "Imported from calendar", style: dotStyle(LEGEND_COLOR, true, false) },
    hasPlanned && { label: "Planned", style: dotStyle(LEGEND_COLOR, true, true) },
  ].filter((item) => !!item);

  const cells: (number | null)[] = [];
  for (let i = 0; i < first_weekday; i++) cells.push(null);
  for (let d = 1; d <= days_in_month; d++) cells.push(d);
  while (cells.length % 7 !== 0) cells.push(null);

  return (
    <div>
      <div className="grid grid-cols-7 mb-1">
        {WEEKDAYS.map((wd) => (
          <div key={wd} className="text-center text-[11px] font-bold uppercase tracking-wider text-secondary py-1.5">{wd}</div>
        ))}
      </div>

      <div className="grid grid-cols-7 gap-px bg-border-subtle rounded-xl overflow-hidden border border-border-subtle shadow-sm">
        {cells.map((day, i) => {
          if (day === null) return <div key={`e${i}`} className="bg-bg-card min-h-[80px]" />;
          const dateStr = `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
          const info = days[dateStr];
          const isToday = dateStr === todayStr;
          const isSelected = dateStr === selectedDay;
          const dayOfWeek = (first_weekday + day - 1) % 7;
          const isWeekend = dayOfWeek >= 5;
          const isFuture = dateStr > todayStr;

          return (
            <button
              key={dateStr}
              onClick={() => onSelectDay(dateStr)}
              className={`bg-bg-card min-h-[80px] p-2 text-left transition-colors relative group
                ${isSelected ? "ring-2 ring-accent ring-inset bg-bg-selected" : "hover:bg-bg-hover"}
                ${isWeekend ? "opacity-60" : ""}
                ${isFuture && info ? "bg-status-info/[0.03]" : ""}`}
            >
              <span className={`text-[13px] font-semibold ${isToday ? "bg-accent text-on-fill px-1.5 py-0.5 rounded-full" : "text-primary"}`}>
                {day}
              </span>
              {info && (
                <div className="mt-1.5 space-y-1">
                  <div className="flex gap-1 flex-wrap">
                    {[...info.markers].sort((a, b) => markerOrder(a) - markerOrder(b)).map((mk) => {
                      const imported = mk.source !== "manual";
                      return (
                        <div key={`${mk.tag}-${mk.source}`} className="w-2.5 h-2.5 rounded-full"
                          style={dotStyle(tagColor(mk.tag, allTags), imported, isFuture)}
                          title={`${mk.tag} · ${imported ? "imported" : "logged"}${isFuture ? " (planned)" : ""}`}
                        />
                      );
                    })}
                  </div>
                  <div className={`text-[11px] font-medium tabular-nums ${isFuture ? "text-status-info/70" : "text-secondary"}`}>
                    {formatDayDuration(info)}
                  </div>
                </div>
              )}
            </button>
          );
        })}
      </div>

      {legend.length > 1 && (
        <div className="flex justify-end gap-4 mt-2">
          {legend.map((item) => (
            <div key={item.label} className="flex items-center gap-1.5 text-[11px] text-secondary">
              <span className="w-2.5 h-2.5 rounded-full shrink-0" style={item.style} />
              {item.label}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Entry form — shared by "add entry" and "edit entry" inside the day panel
// ---------------------------------------------------------------------------

function EntryForm({
  initial, durationOnly = false, projectTags, submitLabel, onSubmit, onCancel,
}: {
  initial: EntryValues; durationOnly?: boolean; projectTags: ProjectTag[]; submitLabel: string;
  onSubmit: (values: EntryValues) => Promise<void>; onCancel: () => void;
}) {
  const [values, setValues] = useState<EntryValues>(initial);
  const [saving, setSaving] = useState(false);
  const minutes = durationOnly ? parseDuration(values.duration) : slotMinutes(values.start, values.end);
  const valid = !!values.tag && minutes != null && minutes > 0 && minutes <= MAX_DAY_MINUTES;

  async function submit() {
    if (!valid || saving) return;
    setSaving(true);
    await onSubmit(values);
    setSaving(false);
  }

  return (
    <div className="flex items-center gap-2 flex-wrap">
      <select value={values.tag} onChange={(e) => setValues({ ...values, tag: e.target.value })}
        className={`${inputCls} w-[170px]`}>
        <option value="" disabled>Project…</option>
        {projectTags.map((p) => <option key={p.tag} value={p.tag}>{p.title}</option>)}
      </select>
      {durationOnly ? (
        <input type="text" value={values.duration} onChange={(e) => setValues({ ...values, duration: e.target.value })}
          onKeyDown={(e) => e.key === "Enter" && submit()}
          placeholder="e.g. 1h 30m" title="Duration" className={`${inputCls} w-[90px] tabular-nums`} />
      ) : (
        <>
          <input type="time" value={values.start} onChange={(e) => setValues({ ...values, start: e.target.value })} className={inputCls} />
          <span className="text-xs text-muted">–</span>
          <input type="time" value={values.end} onChange={(e) => setValues({ ...values, end: e.target.value })} className={inputCls} />
        </>
      )}
      <input type="text" value={values.title} onChange={(e) => setValues({ ...values, title: e.target.value })}
        onKeyDown={(e) => e.key === "Enter" && submit()}
        placeholder="Title (optional)" className={`${inputCls} flex-1 min-w-[140px]`} />
      <button onClick={submit} disabled={!valid || saving}
        className="px-2.5 py-1 rounded-md bg-accent text-on-fill text-xs font-medium hover:bg-accent/90 disabled:opacity-40 disabled:cursor-not-allowed transition-colors">
        {submitLabel}
      </button>
      <button onClick={onCancel} className="px-2 py-1 text-xs text-muted hover:text-secondary transition-colors">Cancel</button>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Day Detail
// ---------------------------------------------------------------------------

/** The entries of a day, or of the whole month if `day` is null. */
function EntryList({
  day, heading, events, allTags, projectTags, defaultTag, onClose, onDataChanged,
}: {
  day: string | null; heading: string; events: TimeEvent[]; allTags: string[];
  projectTags: ProjectTag[]; defaultTag: string;
  onClose: () => void; onDataChanged: () => void;
}) {
  const { showMessage } = useStatusBar();
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);

  const selection = useListSelection({
    kind: "time_entries", rows: events, keyOf: (ev) => ev.key, enabled: !adding && editing === null,
  });

  const timedEvents = events.filter((e) => !e.all_day);
  const allDayEvents = events.filter((e) => e.all_day);
  const timedHours = timedEvents.reduce((sum, e) => sum + e.duration_hours, 0);
  const totalLabel = [
    allDayEvents.length > 0 ? `${allDayEvents.length}d` : "",
    timedHours > 0 ? formatHours(timedHours) : "",
  ].filter(Boolean).join(" + ") || "0m";

  async function addEntry(v: EntryValues) {
    const res = await rpc("timetracking.add_manual_entry", {
      tag: v.tag, title: v.title || null, date: day, start_time: v.start, end_time: v.end,
    });
    if (res.ok) {
      setAdding(false);
      onDataChanged();
    } else {
      showMessage(res.error || "The entry could not be added.", { type: "error" });
    }
  }

  async function updateEntry(ev: TimeEvent, v: EntryValues) {
    const when = ev.duration_only
      ? { duration_minutes: parseDuration(v.duration) }
      : { start_time: v.start, end_time: v.end };
    const res = await rpc("timetracking.update_manual_entry", {
      entry_id: ev.entry_id, tag: v.tag, title: v.title || null, date: ev.date, ...when,
    });
    if (res.ok) {
      setEditing(null);
      onDataChanged();
    } else {
      showMessage(res.error || "The entry could not be updated.", { type: "error" });
    }
  }

  async function deleteEntry(ev: TimeEvent) {
    const res = await rpc("timetracking.delete_manual_entry", { entry_id: ev.entry_id });
    if (res.ok) {
      setDeleting(null);
      onDataChanged();
    } else {
      showMessage(res.error || "The entry could not be deleted.", { type: "error" });
    }
  }

  return (<>
    <div className="mx-5 mb-4 rounded-xl border border-border-subtle bg-bg-card shadow-sm">
      <div className="flex items-center justify-between px-3 py-2 border-b border-border-subtle">
        <div className="flex items-center gap-2">
          <Calendar size={14} className="text-secondary" />
          <span className="text-sm font-bold text-primary">{heading}</span>
          <span className="text-xs text-secondary font-medium tabular-nums">{totalLabel} total</span>
        </div>
        {day && (
          <button onClick={onClose} className="p-1 rounded text-muted hover:text-primary hover:bg-bg-hover transition-colors" title="Close">
            <X size={14} />
          </button>
        )}
      </div>

      {events.length === 0 ? (
        <div className="px-3 py-4 text-sm text-muted text-center">Nothing tracked on this day.</div>
      ) : (
        <SelectableList selection={selection} className="divide-y divide-border-subtle">
          {events.map((ev) => {
            const isManual = ev.entry_id != null;
            const key = ev.key;
            if (editing === key) {
              return (
                <div key={key} className="px-3 py-2.5 bg-bg-hover/40">
                  <EntryForm
                    initial={{
                      tag: ev.tag, title: ev.title, start: toTimeInput(ev.begin), end: ev.end ? toTimeInput(ev.end) : "",
                      duration: formatHours(ev.duration_hours),
                    }}
                    durationOnly={ev.duration_only}
                    projectTags={projectTags}
                    submitLabel="Save"
                    onSubmit={(v) => updateEntry(ev, v)}
                    onCancel={() => setEditing(null)}
                  />
                </div>
              );
            }
            return (
              <EntryRow key={key} event={ev}>
                <div className="w-2.5 h-2.5 rounded-full mt-1 shrink-0"
                  style={dotStyle(tagColor(ev.tag, allTags), !isManual, ev.is_future)} />
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <span className={`text-sm font-medium truncate ${ev.title ? "text-primary" : "text-muted"}`}>{ev.title || "No title"}</span>
                    {ev.is_future && (
                      <span className="text-[10px] font-medium px-1.5 py-0.5 rounded-full bg-status-info/10 text-status-info shrink-0">planned</span>
                    )}
                    {ev.tag && (
                      <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded-full shrink-0"
                        style={{ color: `color-mix(in srgb, ${tagColor(ev.tag, allTags)} 55%, var(--color-primary))`, backgroundColor: tagColor(ev.tag, allTags) + "1F" }}>
                        {ev.tag}
                      </span>
                    )}
                    {!isManual && <span className="text-[10px] text-muted shrink-0">imported</span>}
                  </div>
                  <div className="flex items-center gap-3 mt-0.5 text-xs text-secondary">
                    {!day && <span>{formatWeekday(ev.date)}</span>}
                    {ev.all_day
                      ? <span>all day</span>
                      : <>{!ev.duration_only && <span>{formatTime(ev.begin)} – {ev.end ? formatTime(ev.end) : "?"}</span>}
                          <span className="tabular-nums font-medium">{formatHours(ev.duration_hours)}</span></>
                    }
                  </div>
                  {ev.description && (
                    <p className="text-xs text-secondary mt-0.5 line-clamp-2">{ev.description}</p>
                  )}
                  {deleting === key && (
                    <div className="mt-1.5 flex items-center gap-2 text-xs">
                      <span className="text-status-danger">Delete this entry?</span>
                      <button onClick={(e) => { e.stopPropagation(); deleteEntry(ev); }} className="font-medium text-status-danger hover:underline">Delete</button>
                      <button onClick={(e) => { e.stopPropagation(); setDeleting(null); }} className="text-muted hover:text-secondary">Cancel</button>
                    </div>
                  )}
                </div>
                {isManual && deleting !== key && (
                  <div className="flex items-center gap-0.5 opacity-0 group-hover:opacity-100 transition-opacity shrink-0">
                    <button onClick={(e) => { e.stopPropagation(); setEditing(key); setAdding(false); }}
                      className="p-1 rounded text-muted hover:text-primary hover:bg-bg-hover transition-colors" title="Edit">
                      <Pencil size={12} />
                    </button>
                    <button onClick={(e) => { e.stopPropagation(); setDeleting(key); }}
                      className="p-1 rounded text-muted hover:text-status-danger hover:bg-bg-hover transition-colors" title="Delete">
                      <Trash2 size={12} />
                    </button>
                  </div>
                )}
              </EntryRow>
            );
          })}
        </SelectableList>
      )}

      {day && <div className="px-3 py-2 border-t border-border-subtle">
        {adding ? (
          <EntryForm
            initial={{ tag: defaultTag, title: "", start: "09:00", end: "17:00", duration: "" }}
            projectTags={projectTags}
            submitLabel="Add"
            onSubmit={addEntry}
            onCancel={() => setAdding(false)}
          />
        ) : (
          <button onClick={() => { setAdding(true); setEditing(null); }}
            disabled={projectTags.length === 0}
            className="flex items-center gap-1 text-xs font-medium text-accent hover:underline disabled:opacity-40 disabled:no-underline">
            <Plus size={12} />
            Add entry
          </button>
        )}
      </div>}
    </div>
    {/* Outside the card, so that it shows while the calendar still fills the page. */}
    <SelectionBar selection={selection} />
  </>);
}

function EntryRow({ event, children }: { event: TimeEvent; children: React.ReactNode }) {
  const { isSelected, props } = useRow(event.key);
  return (
    <div {...props} data-tag={event.tag ?? undefined}
      className={`px-3 py-2 flex items-start gap-2.5 group transition-colors ${isSelected ? "bg-bg-selected" : ""} ${event.is_future ? "opacity-70" : ""}`}>
      {children}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** "Friday, October 2, 2026" */
function formatLongDate(day: string): string {
  return parseLocalDate(day).toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric", year: "numeric" });
}

/** "Fri, Oct 2" */
function formatWeekday(day: string): string {
  return parseLocalDate(day).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
}

function formatShortDateTime(iso: string, allDay: boolean): string {
  try {
    const d = parseLocalDate(iso);
    const date = d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
    if (allDay) return date;
    return `${date} ${formatTime(iso)}`;
  } catch { return ""; }
}

function formatTime(iso: string): string {
  try {
    const d = new Date(iso);
    return d.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hour12: false });
  } catch { return ""; }
}

function toTimeInput(iso: string): string {
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "";
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function slotMinutes(start: string, end: string): number | null {
  if (!start || !end) return null;
  const toMinutes = (t: string) => +t.slice(0, 2) * 60 + +t.slice(3, 5);
  return toMinutes(end) - toMinutes(start);
}

function formatDayDuration(info: DayInfo): string {
  const parts: string[] = [];
  if (info.all_day_count && info.all_day_count > 0)
    parts.push(`${info.all_day_count}d`);
  if (info.hours > 0) parts.push(formatHours(info.hours));
  return parts.join(" + ") || "0m";
}
