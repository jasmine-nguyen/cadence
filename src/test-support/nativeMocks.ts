// Module stand-ins for render tests: `jest.mock('<module>', () => require('@/test-support/nativeMocks').<name>)`.

/** lucide ships ESM Jest doesn't transform; every icon renders nothing. */
export const iconsMock = new Proxy({}, { get: () => () => null });

/** No notch or home bar: every inset is 0; `SafeAreaView` is a plain View (for `Screen`). */
export const safeAreaMock = {
  useSafeAreaInsets: () => ({ top: 0, bottom: 0, left: 0, right: 0 }),
  SafeAreaView: require('react-native').View,
};

/** expo-router with the screen always focused: `useFocusEffect` runs its effect like `useEffect`. */
export const focusedRouterMock = {
  useFocusEffect: (effect: () => void | (() => void)) => require('react').useEffect(effect, [effect]),
};

/** `@/features/useFocusOrForegroundEffect` with the screen always focused: its effect runs like `useEffect`. */
export const focusEffectMock = {
  useFocusOrForegroundEffect: (effect: () => void | (() => void)) => require('react').useEffect(effect, [effect]),
};
