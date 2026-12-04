import { useCallback } from 'react';
import { AppState } from 'react-native';
import { useFocusEffect } from 'expo-router';

/**
 * `useFocusEffect`, plus a re-run when the app returns to the front while the screen is focused
 * (a tab screen stays focused in the background, so coming back, e.g. from the reminder, fires no
 * focus event). The previous cleanup runs before each re-run. On iOS a return to the front always
 * reports `background` then `active` (RCTAppState sends `background` on will-enter-foreground), so
 * only background → active counts: pulling down Control Center (inactive → active) doesn't. A
 * screen out of focus (a hidden tab) doesn't listen. Pass a `useCallback`'d effect, as with
 * `useFocusEffect`.
 */
export function useFocusOrForegroundEffect(effect: () => void | (() => void)): void {
  useFocusEffect(
    useCallback(() => {
      let cleanup = effect() ?? undefined;
      let last = AppState.currentState;
      const sub = AppState.addEventListener('change', (next) => {
        if (last === 'background' && next === 'active') {
          cleanup?.();
          cleanup = effect() ?? undefined;
        }
        last = next;
      });
      return () => {
        sub.remove();
        cleanup?.();
      };
    }, [effect]),
  );
}
