import { Alert } from 'react-native';
import { pausePlan, ResumedLegDays, resumePlan } from '@/api/server';
import { useServerChange } from '@/features/useServerChange';
import { calendarDay, weekdayDayMonth } from '@/state/dates';
import { PauseDuration } from '@/state/types';

const DAY_MS = 24 * 60 * 60 * 1000;

/** "Thu 10 Dec", "Thu 10 Dec and Sat 12 Dec", "Tue 8 Dec, Thu 10 Dec and Sat 12 Dec". */
function dayList(days: string[]): string {
  const names = days.map(weekdayDayMonth);
  return names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}` : names[0];
}

/** One sentence per kind of change a resume made to leg days its moved runs now sit next to. */
function legDaysMessage(legDays: ResumedLegDays | undefined): string[] {
  if (!legDays) return [];
  const kinds: [string[], string, string][] = [
    [legDays.madeUpperCore, 'is now upper body and core', 'are now upper body and core'],
    [legDays.removed, 'was taken off', 'were taken off'],
    [
      legDays.alreadySent,
      'was already sent to your Gym Monster, so it stays',
      'were already sent to your Gym Monster, so they stay',
    ],
  ];
  return kinds
    .filter(([days]) => days.length > 0)
    .map(([days, one, many]) =>
      days.length > 1
        ? `Your leg days on ${dayList(days)} ${many}, as a moved run is next to them.`
        : `Your leg day on ${dayList(days)} ${one}, as a moved run is next to it.`,
    );
}

/**
 * "Your runs start again on Thu 3 Dec.", plus the 10pm note when the server started them a day later, and what
 * happened to any leg day a moved run landed beside. A plan that hasn't started yet (paused before its first day:
 * nothing moved) starts on its first day instead.
 */
export function resumedMessage(
  resumedFrom: string,
  today: string,
  firstPlanDay: string,
  legDays?: ResumedLegDays,
): string {
  if (firstPlanDay > resumedFrom) return `Your plan starts on ${weekdayDayMonth(firstPlanDay)}.`;
  const lines = [`Your runs start again on ${weekdayDayMonth(resumedFrom)}.`];
  // Rounded: a daylight-saving change makes a calendar day 23 or 25 hours long.
  const days = Math.round((calendarDay(resumedFrom).getTime() - calendarDay(today).getTime()) / DAY_MS);
  if (days > 1) lines.push("Tonight's 10pm watch update has already run, so they start a day later.");
  return [...lines, ...legDaysMessage(legDays)].join(' ');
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
        Alert.alert(
          'Plan resumed',
          resumedMessage(reply.resumedFrom, reply.today, reply.firstPlanDay, reply.legDays),
        );
      },
      "Can't resume this plan from the app.",
      "Couldn't resume your plan. Try again.",
    );
  };

  return { pause, resume, busy };
}
