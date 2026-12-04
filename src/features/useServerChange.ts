import { useRef, useState } from 'react';
import { Alert } from 'react-native';
import { loginRefused, ServerError } from '@/api/server';
import { useStore } from '@/state/store';

/**
 * One change sent to the server (pause, resume, add a run), with the shared error handling: a refused login signs
 * out, a refusal (409) shows `refusedMessage`, anything else `failedMessage`. After a change (or a refused one, to
 * show the truth) it reloads Today, then calls `onChanged`. `run` resolves true only when the change went through;
 * a second call while one is saving is ignored (resolves false).
 */
export function useServerChange(onChanged?: () => void) {
  const { loadToday, signOut } = useStore();
  const [busy, setBusy] = useState(false);
  const saving = useRef(false); // set at once: two taps in one frame both see `busy` false

  const run = async (call: () => Promise<void>, refusedMessage: string, failedMessage: string): Promise<boolean> => {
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
      const refused = e instanceof ServerError && e.status === 409;
      Alert.alert(refused ? refusedMessage : failedMessage);
      if (!refused) return false;
      ok = false;
    } finally {
      saving.current = false;
      setBusy(false);
    }
    await loadToday();
    onChanged?.();
    return ok;
  };

  return { run, busy };
}
