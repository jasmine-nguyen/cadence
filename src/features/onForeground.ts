import { AppState } from 'react-native';

/**
 * Calls `callback` each time the app returns to the front; returns the unsubscribe. On iOS a return always reports
 * `background` then `active` (RCTAppState sends `background` on will-enter-foreground), so only background → active
 * counts: pulling down Control Center (inactive → active) doesn't.
 */
export function onForeground(callback: () => void): () => void {
  let last = AppState.currentState;
  const sub = AppState.addEventListener('change', (next) => {
    if (last === 'background' && next === 'active') callback();
    last = next;
  });
  return () => sub.remove();
}
