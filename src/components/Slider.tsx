import React, { useRef, useState } from 'react';
import { View, PanResponder, StyleSheet, LayoutChangeEvent, GestureResponderEvent } from 'react-native';
import { colors } from '@/theme';

interface SliderProps {
  value: number;
  min: number;
  max: number;
  step?: number;
  /** Every value while dragging. */
  onChange: (v: number) => void;
  /** The final value, once per drag (e.g. to save it). */
  onRelease?: (v: number) => void;
  /** A sideways drag starts: e.g. stop the page scrolling under it. */
  onSlidingStart?: () => void;
  /** That drag ends (released or taken away). */
  onSlidingEnd?: () => void;
}

// Movement (pt) before a touch counts as a sideways drag or a page scroll; within TAP_PX it's a tap.
const DRAG_PX = 4;
const TAP_PX = 6;

/**
 * Minimal draggable slider — cyan fill, `text` knob. It moves on a sideways drag or a tap only:
 * a mostly-vertical swipe that starts on it is left to the page's scroll and changes nothing.
 */
export function Slider({ value, min, max, step = 1, onChange, onRelease, onSlidingStart, onSlidingEnd }: SliderProps) {
  const [width, setWidth] = useState(0);
  const widthRef = useRef(0);
  // The track's left edge on screen: touches are read as page x, never as x inside whichever child is hit.
  const trackPageX = useRef(0);
  const hitRef = useRef<React.ComponentRef<typeof View>>(null);
  // The PanResponder is made once, so it reads the latest props through refs.
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  const onReleaseRef = useRef(onRelease);
  onReleaseRef.current = onRelease;
  const onSlidingStartRef = useRef(onSlidingStart);
  onSlidingStartRef.current = onSlidingStart;
  const onSlidingEndRef = useRef(onSlidingEnd);
  onSlidingEndRef.current = onSlidingEnd;
  const lastValue = useRef<number | null>(null);
  // The touch so far: where it started, and whether it became a sideways drag or a page scroll.
  const start = useRef({ x: 0, y: 0 });
  const mode = useRef<'pending' | 'drag' | 'scroll'>('pending');

  const clampToStep = (raw: number) => {
    const clamped = Math.max(min, Math.min(max, raw));
    return Math.round(clamped / step) * step;
  };

  const fromX = (x: number) => {
    if (widthRef.current === 0) return value;
    const ratio = Math.max(0, Math.min(1, x / widthRef.current));
    return clampToStep(min + ratio * (max - min));
  };

  const measureTrack = () =>
    hitRef.current?.measureInWindow((x) => {
      trackPageX.current = x;
    });

  const move = (pageX: number) => {
    lastValue.current = fromX(pageX - trackPageX.current);
    onChangeRef.current(lastValue.current);
  };
  const save = () => {
    if (lastValue.current !== null) onReleaseRef.current?.(lastValue.current);
    lastValue.current = null;
  };
  const endTouch = () => {
    if (mode.current === 'drag') onSlidingEndRef.current?.();
    mode.current = 'pending';
  };
  const moved = (e: GestureResponderEvent) => ({
    dx: e.nativeEvent.pageX - start.current.x,
    dy: e.nativeEvent.pageY - start.current.y,
  });

  const pan = useRef(
    PanResponder.create({
      // Needed for a tap. A vertical swipe is handed to the page through the termination request.
      onStartShouldSetPanResponder: () => true,
      onPanResponderGrant: (e) => {
        measureTrack(); // the page may have scrolled since layout
        start.current = { x: e.nativeEvent.pageX, y: e.nativeEvent.pageY };
        mode.current = 'pending';
        lastValue.current = null;
      },
      onPanResponderMove: (e) => {
        const { dx, dy } = moved(e);
        if (mode.current === 'pending') {
          if (Math.abs(dx) > DRAG_PX && Math.abs(dx) > Math.abs(dy)) {
            mode.current = 'drag';
            onSlidingStartRef.current?.();
          } else if (Math.abs(dy) > DRAG_PX) {
            mode.current = 'scroll';
          }
        }
        if (mode.current === 'drag') move(e.nativeEvent.pageX);
      },
      // Before a sideways drag the page's scroll may take the touch; during one it can't.
      onPanResponderTerminationRequest: () => mode.current !== 'drag',
      onPanResponderRelease: (e) => {
        const { dx, dy } = moved(e);
        if (mode.current === 'pending' && Math.abs(dx) <= TAP_PX && Math.abs(dy) <= TAP_PX) move(e.nativeEvent.pageX);
        save();
        endTouch();
      },
      // Taken away: a real drag still saves where it stopped; a scroll set nothing, so saves nothing.
      onPanResponderTerminate: () => {
        save();
        endTouch();
      },
    }),
  ).current;

  const onLayout = (e: LayoutChangeEvent) => {
    const w = e.nativeEvent.layout.width;
    widthRef.current = w;
    setWidth(w);
    measureTrack();
  };

  const pct = max > min ? (value - min) / (max - min) : 0;
  const knobX = pct * width;

  return (
    <View ref={hitRef} style={styles.hit} onLayout={onLayout} {...pan.panHandlers}>
      <View pointerEvents="none" style={styles.track}>
        <View style={[styles.fill, { width: `${pct * 100}%` }]} />
      </View>
      <View pointerEvents="none" style={[styles.knob, { left: knobX - 9 }]} />
    </View>
  );
}

const styles = StyleSheet.create({
  hit: { height: 22, justifyContent: 'center' },
  track: { height: 6, borderRadius: 3, backgroundColor: colors.stroke, overflow: 'hidden' },
  fill: { height: '100%', backgroundColor: colors.accentCyan, borderRadius: 3 },
  knob: {
    position: 'absolute',
    width: 18,
    height: 18,
    borderRadius: 9,
    backgroundColor: colors.text,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.4,
    shadowRadius: 6,
    elevation: 3,
  },
});
