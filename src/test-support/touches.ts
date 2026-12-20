let lastStamp = 0;

/**
 * One finger at page point (pageX, pageY), in the shape PanResponder reads: the event plus the responder system's
 * touch history. `active: false` is a lifted finger (a release); `at` is its timestamp (default: one after the last).
 */
export function panTouch(pageX: number, pageY: number, { active = true, at }: { active?: boolean; at?: number } = {}) {
  const stamp = at ?? lastStamp + 1;
  lastStamp = stamp;
  return {
    nativeEvent: { pageX, pageY, locationX: pageX, locationY: pageY, timestamp: stamp, touches: [], changedTouches: [] },
    touchHistory: {
      numberActiveTouches: active ? 1 : 0,
      indexOfSingleActiveTouch: 0,
      mostRecentTimeStamp: stamp,
      touchBank: [
        {
          touchActive: active,
          startPageX: pageX, startPageY: pageY, startTimeStamp: stamp,
          currentPageX: pageX, currentPageY: pageY, currentTimeStamp: stamp,
          previousPageX: pageX, previousPageY: pageY, previousTimeStamp: stamp,
        },
      ],
    },
  };
}
