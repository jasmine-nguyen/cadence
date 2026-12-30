import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { fetchPeriodStarts, syncHealthPeriodStarts } from '@/api/server';
import { onForeground } from '@/features/onForeground';
import { healthPeriodStarts } from '@/health/healthPeriodStarts';
import { readMenstrualFlow } from '@/health/periodHealth';
import { addIsoDays, calendarDay, isoDate } from '@/state/dates';

/** How far back starts are sent: the server's limit for a period start (a year). */
const SEND_DAYS_BACK = 365;
/** Read this much further back, so a period that began just before the year is seen by its real first day. */
const READ_EXTRA_DAYS = 45;

export interface HealthPeriodSync {
  /** While Health is connected: whether its last read found a start (false: the screen says nothing was found). Null otherwise or before a read. */
  found: boolean | null;
  /** Counts the syncs sent, so Settings knows to reload her starts. */
  synced: number;
  /** Re-reads whether Health is connected and, if so, syncs now (Settings' Connect tap). */
  syncNow: () => Promise<void>;
}

/**
 * Syncs her Apple Health period starts to Cadence while Health is connected (`source` on GET /period-starts, for all
 * her phones): on start, on each return to the front and on `syncNow`. An empty read sends nothing: it may only mean
 * permission was turned off, and the server would then keep every date anyway. Failures are silent (the next open
 * tries again) and never log dates. Only the newest read's result is used.
 */
export function useHealthPeriodSync(enabled = true): HealthPeriodSync {
  const [found, setFound] = useState<boolean | null>(null);
  const [synced, setSynced] = useState(0);
  const latest = useRef(0);

  const syncNow = useCallback(async () => {
    const request = ++latest.current;
    const current = () => request === latest.current;
    try {
      const { source } = await fetchPeriodStarts();
      if (source !== 'health') {
        if (current()) setFound(null);
        return;
      }
      const today = isoDate(new Date());
      const samples = await readMenstrualFlow(calendarDay(addIsoDays(today, -(SEND_DAYS_BACK + READ_EXTRA_DAYS))));
      const starts = healthPeriodStarts(samples, addIsoDays(today, -SEND_DAYS_BACK));
      if (!current()) return;
      if (starts.length === 0) {
        setFound(false);
        return;
      }
      await syncHealthPeriodStarts(starts);
      if (!current()) return;
      setFound(true);
      setSynced((n) => n + 1);
    } catch {
      // Silent: offline, Health unavailable or a refusal. The next open or return to the front tries again.
    }
  }, []);

  useEffect(() => {
    if (!enabled) {
      latest.current++; // a sync still answering for the last login is dropped
      setFound(null);
      return;
    }
    void syncNow();
    return onForeground(() => void syncNow());
  }, [enabled, syncNow]);

  return { found, synced, syncNow };
}

const HealthPeriodSyncContext = createContext<HealthPeriodSync>({
  found: null,
  synced: 0,
  syncNow: async () => {},
});

/** Runs the Health sync once for the whole app while `enabled` (she's signed in), whichever screen is open. */
export function HealthPeriodSyncProvider({ enabled, children }: { enabled: boolean; children: React.ReactNode }) {
  const sync = useHealthPeriodSync(enabled);
  return <HealthPeriodSyncContext.Provider value={sync}>{children}</HealthPeriodSyncContext.Provider>;
}

/** The app's one Health sync, for Settings. */
export function useHealthPeriodState(): HealthPeriodSync {
  return useContext(HealthPeriodSyncContext);
}
