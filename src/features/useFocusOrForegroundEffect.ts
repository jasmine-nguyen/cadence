import { useCallback } from 'react';
import { useFocusEffect } from 'expo-router';
import { onForeground } from '@/features/onForeground';

/**
 * `useFocusEffect`, plus a re-run when the app returns to the front while the screen is focused
 * (a tab screen stays focused in the background, so coming back, e.g. from the reminder, fires no
 * focus event). The previous cleanup runs before each re-run. A screen out of focus (a hidden tab)
 * doesn't listen. Pass a `useCallback`'d effect, as with `useFocusEffect`.
 */
export function useFocusOrForegroundEffect(effect: () => void | (() => void)): void {
  useFocusEffect(
    useCallback(() => {
      let cleanup = effect() ?? undefined;
      const unsubscribe = onForeground(() => {
        cleanup?.();
        cleanup = effect() ?? undefined;
      });
      return () => {
        unsubscribe();
        cleanup?.();
      };
    }, [effect]),
  );
}
