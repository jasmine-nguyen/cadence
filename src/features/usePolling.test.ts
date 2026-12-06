import { act } from 'react-test-renderer';
import { usePolling } from '@/features/usePolling';
import { renderHook } from '@/test-support/hooks';

let active = true;
const request = jest.fn();
const onReply = jest.fn();
const onError = jest.fn();

async function after(ms: number) {
  await act(async () => {
    jest.advanceTimersByTime(ms);
  });
}

beforeEach(() => {
  jest.clearAllMocks();
  jest.useFakeTimers();
  active = true;
});
afterEach(() => jest.useRealTimers());

// A slow reply holds the next request back, so the server never gets two at once.
test('usePolling waits for each reply before asking again', async () => {
  let reply!: (value: string) => void;
  request.mockImplementation(() => new Promise((resolve) => (reply = resolve)));
  const { unmount } = await renderHook(() => usePolling(active, request, onReply, onError));

  await after(2000);
  await after(6000);
  expect(request).toHaveBeenCalledTimes(1);

  await act(async () => reply('first'));
  expect(onReply).toHaveBeenCalledWith('first');
  await after(2000);
  expect(request).toHaveBeenCalledTimes(2);
  unmount();
});

// Turning it off stops the polling and drops a reply still on its way.
test('usePolling stops when no longer active, ignoring the reply in flight', async () => {
  let reply!: (value: string) => void;
  request.mockImplementation(() => new Promise((resolve) => (reply = resolve)));
  const { rerender, unmount } = await renderHook(() => usePolling(active, request, onReply, onError));
  await after(2000);

  active = false;
  await rerender();
  await act(async () => reply('late'));
  await after(10_000);
  expect(onReply).not.toHaveBeenCalled();
  expect(request).toHaveBeenCalledTimes(1);
  unmount();
});

// A refused or failed request goes to the caller once and ends the polling.
test('usePolling hands a failed request to onError and stops', async () => {
  const refused = new Error('refused');
  request.mockRejectedValue(refused);
  const { unmount } = await renderHook(() => usePolling(active, request, onReply, onError));

  await after(2000);
  await after(10_000);
  expect(onError).toHaveBeenCalledTimes(1);
  expect(onError).toHaveBeenCalledWith(refused);
  expect(request).toHaveBeenCalledTimes(1);
  unmount();
});
