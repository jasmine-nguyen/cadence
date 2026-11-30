/** A fake `fetch` for app tests. Use with `afterEach(restoreFetch)`. */

// Fetch may be undefined in the test environment, so assign it directly and put it back after.
const realFetch = globalThis.fetch;

/** Every call replies with `status` and the JSON `body`; returns the fake to inspect its calls. */
export function replyWith(status: number, body: object) {
  const fake = jest.fn().mockResolvedValue({ ok: status < 400, status, json: async () => body });
  globalThis.fetch = fake as unknown as typeof fetch;
  return fake;
}

export function restoreFetch() {
  globalThis.fetch = realFetch;
}
