/**
 * The iOS keychain (`expo-secure-store`), kept in memory. Use it with
 * `jest.mock('expo-secure-store', () => require('@/test-support/secureStore').secureStoreModule)`.
 */

const items = new Map<string, string>();

export const secureStoreModule = {
  setItemAsync: async (key: string, value: string) => void items.set(key, value),
  getItemAsync: async (key: string) => items.get(key) ?? null,
  deleteItemAsync: async (key: string) => void items.delete(key),
};

/** Empty the keychain, so each test starts with a phone that has stored nothing. */
export function clearSecureStore(): void {
  items.clear();
}
