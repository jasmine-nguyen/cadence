/**
 * Shared setup for tests that reach Cognito or the app's server: a test login config and fetch stubs.
 * Mock the config with `jest.mock('@/config', () => require('@/test-support/cognito').testConfigModule)`
 * and restore fetch with `afterEach(restoreFetch)`.
 */

export const testConfigModule = {
  cadenceConfig: {
    region: 'ap-southeast-2',
    userPoolClientId: 'test-client',
    apiUrl: '',
    userPoolId: 'ap-southeast-2_test',
  },
};

// Fetch may be undefined in the test environment, so assign it directly and put it back after.
const realFetch = globalThis.fetch;

export function restoreFetch() {
  globalThis.fetch = realFetch;
}

export function replyWith(status: number, body: object) {
  const fake = jest.fn().mockResolvedValue({ ok: status < 400, status, json: async () => body });
  globalThis.fetch = fake as unknown as typeof fetch;
  return fake;
}

// A reply whose body isn't JSON, e.g. an HTML error page from a proxy.
export function replyWithoutJson(status: number) {
  const fake = jest.fn().mockResolvedValue({
    ok: status < 400,
    status,
    json: async () => {
      throw new SyntaxError('Unexpected token <');
    },
  });
  globalThis.fetch = fake as unknown as typeof fetch;
  return fake;
}

export function failToConnect() {
  const fake = jest.fn().mockRejectedValue(new TypeError('Network request failed'));
  globalThis.fetch = fake as unknown as typeof fetch;
  return fake;
}
