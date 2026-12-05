import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { View } from 'react-native';
import { Slider } from '@/components/Slider';

// A touch at page point (x, y), in the shape PanResponder reads. The track starts at x = 0.
let stamp = 0;
function touchAt(x: number, y: number) {
  stamp += 1;
  const record = { touchActive: true, currentPageX: x, currentPageY: y, currentTimeStamp: stamp, previousPageX: x, previousPageY: y };
  return {
    nativeEvent: { pageX: x, pageY: y },
    touchHistory: { numberActiveTouches: 1, indexOfSingleActiveTouch: 0, mostRecentTimeStamp: stamp, touchBank: [record] },
  };
}

// A touch at `x` across the slider, level with it.
const touch = (x: number) => touchAt(x, 0);

// `trackPageX`: where the track starts on screen (its measureInWindow x).
function renderSlider(props: Partial<React.ComponentProps<typeof Slider>> = {}, trackPageX = 0) {
  const onChange = jest.fn();
  const onRelease = jest.fn();
  let tree!: TestRenderer.ReactTestRenderer;
  const element = (extra: Partial<React.ComponentProps<typeof Slider>>) => (
    <Slider value={500} min={300} max={800} step={10} onChange={onChange} onRelease={onRelease} {...props} {...extra} />
  );
  act(() => {
    tree = TestRenderer.create(element({}));
  });
  tree.root.findAllByType(View)[0].instance.measureInWindow = (cb: (x: number, y: number, w: number, h: number) => void) =>
    cb(trackPageX, 0, 500, 30);
  const hit = () => tree.root.findAllByType(View)[0].props;
  act(() => hit().onLayout({ nativeEvent: { layout: { width: 500 } } }));
  return { onChange, onRelease, hit, rerender: (extra: Partial<React.ComponentProps<typeof Slider>>) => act(() => tree.update(element(extra))) };
}

test('[A7] a sideways drag reports every value while moving and saves once, with the last value, on release', () => {
  const { onChange, onRelease, hit } = renderSlider();
  act(() => {
    // Touching down alone sets nothing: it may be the start of a page scroll.
    hit().onResponderGrant(touch(100));
    hit().onResponderMove(touch(250));
    hit().onResponderMove(touch(352));
  });
  expect(onChange.mock.calls.map(([v]) => v)).toEqual([550, 650]);
  expect(onRelease).not.toHaveBeenCalled();

  act(() => hit().onResponderRelease(touch(352)));
  expect(onRelease.mock.calls).toEqual([[650]]);

  // A second release with no new drag doesn't save again.
  act(() => hit().onResponderRelease(touch(352)));
  expect(onRelease).toHaveBeenCalledTimes(1);
});

test('[A7] a drag the system takes away still saves where it stopped', () => {
  const { onRelease, hit } = renderSlider();
  act(() => {
    hit().onResponderGrant(touch(0));
    hit().onResponderMove(touch(600));
    hit().onResponderTerminate(touch(600));
  });
  expect(onRelease.mock.calls).toEqual([[800]]);
});

test('[A7] after a re-render a tap calls the newest callbacks with the tapped value', () => {
  const { onRelease, hit, rerender } = renderSlider();
  const newer = { onChange: jest.fn(), onRelease: jest.fn() };
  rerender(newer);
  act(() => {
    hit().onResponderGrant(touch(200));
    hit().onResponderRelease(touch(200));
  });
  expect(newer.onChange).toHaveBeenCalledWith(500);
  expect(newer.onRelease).toHaveBeenCalledWith(500);
  expect(onRelease).not.toHaveBeenCalled();
});


test('a page scroll that starts on the slider and is taken by the scroll view neither moves nor saves it', () => {
  const { onChange, onRelease, hit } = renderSlider();
  act(() => {
    hit().onResponderGrant(touchAt(100, 0));
    hit().onResponderMove(touchAt(102, -30));
    hit().onResponderMove(touchAt(140, -80));
    hit().onResponderTerminate(touchAt(140, -80));
  });
  expect(onChange).not.toHaveBeenCalled();
  expect(onRelease).not.toHaveBeenCalled();
});

test('the page scroll may take the touch before a sideways drag starts, but not during one', () => {
  const { hit } = renderSlider();
  act(() => hit().onResponderGrant(touchAt(100, 0)));
  expect(hit().onResponderTerminationRequest(touchAt(100, 0))).toBe(true);
  act(() => hit().onResponderMove(touchAt(200, 2)));
  expect(hit().onResponderTerminationRequest(touchAt(200, 2))).toBe(false);
});

test('[A1] a touch is read from where the track sits on screen, wherever the page has put it', () => {
  // Track at page x 50..550: a tap at page x 250 is 40% along, i.e. 500.
  const { onChange, onRelease, hit } = renderSlider({}, 50);
  act(() => {
    hit().onResponderGrant(touch(250));
    hit().onResponderRelease(touch(250));
  });
  expect(onChange.mock.calls).toEqual([[500]]);
  expect(onRelease.mock.calls).toEqual([[500]]);
});

test('[A2] a vertical swipe released on the slider, even one that drifts sideways later, neither moves nor saves it', () => {
  const { onChange, onRelease, hit } = renderSlider();
  act(() => {
    hit().onResponderGrant(touchAt(100, 0));
    hit().onResponderMove(touchAt(101, 20));
    hit().onResponderMove(touchAt(300, 22));
    hit().onResponderRelease(touchAt(300, 22));
  });
  expect(onChange).not.toHaveBeenCalled();
  expect(onRelease).not.toHaveBeenCalled();
});

test('[A3] the sliding callbacks bracket a sideways drag only, whether released or taken away', () => {
  const onSlidingStart = jest.fn();
  const onSlidingEnd = jest.fn();
  const { hit } = renderSlider({ onSlidingStart, onSlidingEnd });
  const cases: [string, () => void, number][] = [
    [
      'released drag',
      () => {
        hit().onResponderGrant(touch(100));
        hit().onResponderMove(touch(200));
        hit().onResponderMove(touch(250));
        hit().onResponderRelease(touch(250));
      },
      1,
    ],
    [
      'taken-away drag',
      () => {
        hit().onResponderGrant(touch(100));
        hit().onResponderMove(touch(200));
        hit().onResponderTerminate(touch(200));
      },
      1,
    ],
    [
      'tap',
      () => {
        hit().onResponderGrant(touch(100));
        hit().onResponderRelease(touch(100));
      },
      0,
    ],
    [
      'page scroll',
      () => {
        hit().onResponderGrant(touchAt(100, 0));
        hit().onResponderMove(touchAt(100, 40));
        hit().onResponderTerminate(touchAt(100, 40));
      },
      0,
    ],
  ];
  for (const [name, gesture, calls] of cases) {
    onSlidingStart.mockClear();
    onSlidingEnd.mockClear();
    act(gesture);
    expect([name, onSlidingStart.mock.calls.length, onSlidingEnd.mock.calls.length]).toEqual([name, calls, calls]);
  }
});
