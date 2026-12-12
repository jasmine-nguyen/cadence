import { Alert } from 'react-native';
import { holdNextWeek } from '@/api/server';
import { HOLD_CONFIRM, holdWeekNote, holdWeekRefusalMessage } from '@/features/plan/holdWeekView';
import { useServerChange } from '@/features/useServerChange';

/**
 * Plan's "This is too much": holds next plan week at this week's level, then (whatever the outcome) reloads Today
 * and calls `onChanged`. `setNote` gets a note on what changed: the screen's one `useTransientNote`, so the newest
 * change's note wins. `confirm` asks first (Plan's pill and Today's ease card), then holds.
 */
export function useHoldWeek(onChanged: () => void, setNote: (note: string) => void) {
  const { run, busy } = useServerChange(onChanged);

  const hold = async () => {
    await run(
      async () => setNote(holdWeekNote(await holdNextWeek())),
      (refusal) => holdWeekRefusalMessage(refusal.code),
      "Couldn't hold next week. Try again.",
    );
  };

  const confirm = () =>
    Alert.alert(HOLD_CONFIRM.title, undefined, [
      { text: 'Cancel', style: 'cancel' },
      { text: HOLD_CONFIRM.action, onPress: () => void hold() },
    ]);

  return { hold, confirm, busy };
}
