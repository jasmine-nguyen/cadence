import { useRef, useState } from 'react';
import { Alert } from 'react-native';
import { loginRefused, ServerError } from '@/api/server';
import { useStore } from '@/state/store';

/**
 * One change sent to the server (pause, resume, add a run), with the shared error handling: a refused login signs
 * out, a refusal (409) shows `refusedMessage` (or its text for the refusal), anything else `failedMessage`.
 * After any outcome but a refused login it reloads Today and calls `onChanged`, together: a failed change's reply may be
 * lost after the server saved it, so the screen shows what the server holds. With `reloadOn: 'failure'` (a change
 * that only starts a background job) a change that went through reloads nothing. `run` resolves true only when the
 * change went through; a second call while one is saving is ignored (resolves false).
 */
export function useServerChange(
  onChanged?: () => void,
  { reloadOn = 'always' }: { reloadOn?: 'always' | 'failure' } = {},
) {
  const { loadToday, signOut } = useStore();
  const [busy, setBusy] = useState(false);
  const saving = useRef(false); // set at once: two taps in one frame both see `busy` false

  const run = async (
    call: () => Promise<void>,
    refusedMessage: string | ((refusal: ServerError) => string),
    failedMessage: string,
  ): Promise<boolean> => {
    if (saving.current) return false;
    saving.current = true;
    setBusy(true);
    let ok = true;
    try {
      await call();
    } catch (e) {
      if (loginRefused(e)) {
        await signOut();
        return false;
      }
      if (!(e instanceof ServerError && e.status === 409)) Alert.alert(failedMessage);
      else Alert.alert(typeof refusedMessage === 'string' ? refusedMessage : refusedMessage(e));
      ok = false;
    } finally {
      saving.current = false;
      setBusy(false);
    }
    if (ok && reloadOn === 'failure') return true;
    const today = loadToday();
    onChanged?.(); // at the same time: the screen she is on never waits for Today
    await today;
    return ok;
  };

  return { run, busy };
}
