import { useState } from 'react';
import { Alert } from 'react-native';
import { loginRefused, pausePlan, resumePlan, ServerError } from '@/api/server';
import { calendarDay, dayMonth, titleCaseWeekday, WEEKDAYS } from '@/state/dates';
import { useStore } from '@/state/store';
import { PauseDuration } from '@/state/types';

const DAY_MS = 24 * 60 * 60 * 1000;

/** "Your runs start again on Thu 3 Dec.", plus the 10pm note when the server started them a day later. */
export function resumedMessage(resumedFrom: string, today: string): string {
  const weekday = titleCaseWeekday(WEEKDAYS[calendarDay(resumedFrom).getDay()]);
  const message = `Your runs start again on ${weekday} ${dayMonth(resumedFrom)}.`;
  // Rounded: a daylight-saving change makes a calendar day 23 or 25 hours long.
  const days = Math.round((calendarDay(resumedFrom).getTime() - calendarDay(today).getTime()) / DAY_MS);
  return days > 1
    ? `${message} Tonight's 10pm watch update has already run, so they start a day later.`
    : message;
}

/**
 * Pause and Resume of the real plan, shared by Settings, Plan and Today. After a change
 * (or a refused one, to show the truth) it reloads Today, then calls `onChanged`.
 */
export function usePlanPause(onChanged?: () => void) {
  const { loadToday, signOut } = useStore();
  const [busy, setBusy] = useState(false);

  const run = async (call: () => Promise<void>, refusedMessage: string, failedMessage: string) => {
    setBusy(true);
    try {
      await call();
    } catch (e) {
      if (loginRefused(e)) {
        await signOut();
        return;
      }
      const refused = e instanceof ServerError && e.status === 409;
      Alert.alert(refused ? refusedMessage : failedMessage);
      if (!refused) return;
    } finally {
      setBusy(false);
    }
    await loadToday();
    onChanged?.();
  };

  const pause = (duration: PauseDuration) =>
    run(
      async () => {
        await pausePlan(duration);
      },
      'Your plan was already paused.',
      "Couldn't pause your plan. Try again.",
    );

  const resume = () =>
    run(
      async () => {
        const reply = await resumePlan();
        Alert.alert('Plan resumed', resumedMessage(reply.resumedFrom, reply.today));
      },
      "Can't resume this plan from the app.",
      "Couldn't resume your plan. Try again.",
    );

  return { pause, resume, busy };
}
