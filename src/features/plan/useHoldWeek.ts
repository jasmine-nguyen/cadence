import { Alert } from 'react-native';
import { holdNextWeek } from '@/api/server';
import { HOLD_CONFIRM, holdWeekNote, holdWeekRefusalMessage } from '@/features/plan/holdWeekView';
import { useServerChange } from '@/features/useServerChange';

/**
 * "Ease next week only" on Plan's Intensity sheet: holds next plan week at this week's level, then (whatever the outcome) reloads Today
 * and calls `onChanged`. `setNote` gets a note on what changed: the screen's one `useTransientNote`, so the newest
 * change's note wins. `confirm` asks first (the sheet and Today's ease card), then calls
 * `onConfirmed` (the sheet closes) and holds.
 */
export function useHoldWeek(onChanged: () => void, setNote: (note: string) => void) {
  const { run, busy } = useServerChange(onChanged);

  const hold = async () => {
    await run(
      async () => setNote(holdWeekNote(await holdNextWeek())),
      holdWeekRefusalMessage,
      "Couldn't hold next week. Try again.",
    );
  };

  const confirm = (onConfirmed?: () => void) =>
    Alert.alert(HOLD_CONFIRM.title, undefined, [
      { text: 'Cancel', style: 'cancel' },
      {
        text: HOLD_CONFIRM.action,
        onPress: () => {
          onConfirmed?.();
          void hold();
        },
      },
    ]);

  return { hold, confirm, busy };
}
