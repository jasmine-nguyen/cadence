import { useCallback, useEffect, useMemo, useState } from 'react';
import { fetchPlan } from '@/api/server';
import { useServerData } from '@/api/useServerData';
import { onForeground } from '@/features/onForeground';
import { toPlanView } from '@/features/plan/planView';
import { mondayOf } from '@/state/dates';
import { PlanDay, Units } from '@/state/types';
import { StripWeek, stripWeeks } from './stripWeeks';
import type { TodayView } from './todayView';

/** What the header needs to swipe the strip through the plan's weeks and pick a day. */
export interface WeekBrowse {
  weeks: StripWeek[];
  /** Into `weeks`: the one showing. */
  index: number;
  onIndex: (index: number) => void;
  /** ISO date of the day shown below the strip. */
  selected: string;
  onSelect: (isoDate: string) => void;
  /** A day outside the plan (before a mid-week start) can't be picked. */
  canSelect: (isoDate: string) => boolean;
}

/**
 * Swiping Today's week strip to other plan weeks and tapping a day to see what's on it. `browse` is null until the plan
 * loads, while paused and when `enabled` is false (no real plan day showing): the strip then shows this week only. `day`
 * is the picked day, null for today. Coming back to the app goes back to today, so the reminder always opens on it.
 */
export function useWeekBrowse(
  view: TodayView,
  units: Units,
  enabled: boolean,
): { browse: WeekBrowse | null; day: PlanDay | null; backToToday: () => void } {
  const { data } = useServerData(fetchPlan);
  const { today } = view;
  const plan = enabled && today && data && !('state' in data) && data.status === 'active' ? data : null;
  // Null: this week, today.
  const [monday, setMonday] = useState<string | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const backToToday = () => {
    setMonday(null);
    setPicked(null);
  };
  useEffect(() => onForeground(backToToday), []);

  const weeks = useMemo(() => (plan && today ? stripWeeks(view, plan, today) : []), [plan, view, today]);
  const days = useMemo(
    () => new Map(plan ? toPlanView(plan, units).weeks.flatMap((w) => w.days.map((d) => [d.isoDate, d])) : []),
    [plan, units],
  );
  // Stable, so a swipe re-renders no strip page.
  const onSelect = useCallback((iso: string) => setPicked(iso === today ? null : iso), [today]);
  const canSelect = useCallback((iso: string) => iso === today || days.has(iso), [today, days]);
  if (!plan || !today) return { browse: null, day: null, backToToday };

  const day = picked && picked !== today ? (days.get(picked) ?? null) : null;
  const indexOf = (key: string) => weeks.findIndex((week) => week.monday === key);
  const shown = monday ? indexOf(monday) : -1;
  return {
    browse: {
      weeks,
      index: shown === -1 ? indexOf(mondayOf(today)) : shown,
      onIndex: (index) => setMonday(weeks[index]?.monday ?? null),
      selected: day?.isoDate ?? today,
      onSelect,
      canSelect,
    },
    day,
    backToToday,
  };
}
