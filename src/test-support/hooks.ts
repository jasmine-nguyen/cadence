import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';

/**
 * Renders `useHook` in a bare component. `result.current` is its latest value; `rerender` renders it
 * again (e.g. after a variable `useHook` reads changed); `unmount` is safe to call twice.
 */
export async function renderHook<T>(useHook: () => T) {
  const result = {} as { current: T };
  function Probe() {
    result.current = useHook();
    return null;
  }
  let renderer: TestRenderer.ReactTestRenderer | undefined;
  await act(async () => {
    renderer = TestRenderer.create(React.createElement(Probe));
  });
  const rerender = async () => {
    await act(async () => renderer?.update(React.createElement(Probe)));
  };
  const unmount = () => {
    act(() => renderer?.unmount());
    renderer = undefined;
  };
  return { result, rerender, unmount };
}

/** Moves fake timers on by `ms` inside `act`, then lets the promises they started settle. */
export async function advanceTimers(ms: number) {
  await act(async () => {
    jest.advanceTimersByTime(ms);
  });
  await act(async () => {});
}
