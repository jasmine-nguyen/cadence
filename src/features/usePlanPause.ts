import { Alert } from 'react-native';
import { pausePlan, resumePlan } from '@/api/server';
import { useServerChange } from '@/features/useServerChange';
import { calendarDay, dayMonth, weekdayName } from '@/state/dates';
import { PauseDuration } from '@/state/types';

const DAY_MS = 24 * 60 * 60 * 1000;

/**
 * "Your runs start again on Thu 3 Dec.", plus the 10pm note when the server started them a day later. A plan that
 * hasn't started yet (paused before its first day: nothing moved) starts on its first day instead.
 */
export function resumedMessage(resumedFrom: string, today: string, firstPlanDay: string): string {
  if (firstPlanDay > resumedFrom) return `Your plan starts on ${weekdayName(firstPlanDay)} ${dayMonth(firstPlanDay)}.`;
  const weekday = weekdayName(resumedFrom);
  const message = `Your runs start again on ${weekday} ${dayMonth(resumedFrom)}.`;
  // Rounded: a daylight-saving change makes a calendar day 23 or 25 hours long.
  const days = Math.round((calendarDay(resumedFrom).getTime() - calendarDay(today).getTime()) / DAY_MS);
  return days > 1
    ? `${message} Tonight's 10pm watch update has already run, so they start a day later.`
    : message;
}

/**
 * Pause and Resume of the real plan, shared by Settings, Plan and Today. After a change
 * (or a failed one, to show the truth) it reloads Today, then calls `onChanged`.
 */
export function usePlanPause(onChanged?: () => void) {
  const { run, busy } = useServerChange(onChanged);

  const pause = async (duration: PauseDuration) => {
    await run(
      async () => {
        await pausePlan(duration);
      },
      'Your plan was already paused.',
      "Couldn't pause your plan. Try again.",
    );
  };

  const resume = async () => {
    await run(
      async () => {
        const reply = await resumePlan();
        Alert.alert('Plan resumed', resumedMessage(reply.resumedFrom, reply.today, reply.firstPlanDay));
      },
      "Can't resume this plan from the app.",
      "Couldn't resume your plan. Try again.",
    );
  };

  return { pause, resume, busy };
}
