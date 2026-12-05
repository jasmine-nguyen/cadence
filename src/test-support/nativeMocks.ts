// Module stand-ins for render tests: `jest.mock('<module>', () => require('@/test-support/nativeMocks').<name>)`.

/** lucide ships ESM Jest doesn't transform; every icon renders nothing. */
export const iconsMock = new Proxy({}, { get: () => () => null });

/** No notch or home bar: every inset is 0, and `SafeAreaView` is a plain View. */
export const safeAreaMock = {
  useSafeAreaInsets: () => ({ top: 0, bottom: 0, left: 0, right: 0 }),
  SafeAreaView: require('react-native').View,
};
