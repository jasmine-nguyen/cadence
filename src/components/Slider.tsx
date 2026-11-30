import React, { useRef, useState } from 'react';
import { View, PanResponder, StyleSheet, LayoutChangeEvent } from 'react-native';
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
}

/** Minimal draggable slider — cyan fill, `text` knob. */
export function Slider({ value, min, max, step = 1, onChange, onRelease }: SliderProps) {
  const [width, setWidth] = useState(0);
  const widthRef = useRef(0);
  // The PanResponder is made once, so it reads the latest props through refs.
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  const onReleaseRef = useRef(onRelease);
  onReleaseRef.current = onRelease;
  const lastValue = useRef<number | null>(null);

  const clampToStep = (raw: number) => {
    const clamped = Math.max(min, Math.min(max, raw));
    return Math.round(clamped / step) * step;
  };

  const fromX = (x: number) => {
    if (widthRef.current === 0) return value;
    const ratio = Math.max(0, Math.min(1, x / widthRef.current));
    return clampToStep(min + ratio * (max - min));
  };

  const move = (x: number) => {
    lastValue.current = fromX(x);
    onChangeRef.current(lastValue.current);
  };
  const release = () => {
    if (lastValue.current !== null) onReleaseRef.current?.(lastValue.current);
    lastValue.current = null;
  };

  const pan = useRef(
    PanResponder.create({
      onStartShouldSetPanResponder: () => true,
      onMoveShouldSetPanResponder: () => true,
      onPanResponderGrant: (e) => move(e.nativeEvent.locationX),
      onPanResponderMove: (e) => move(e.nativeEvent.locationX),
      onPanResponderRelease: release,
      onPanResponderTerminate: release,
    }),
  ).current;

  const onLayout = (e: LayoutChangeEvent) => {
    const w = e.nativeEvent.layout.width;
    widthRef.current = w;
    setWidth(w);
  };

  const pct = max > min ? (value - min) / (max - min) : 0;
  const knobX = pct * width;

  return (
    <View style={styles.hit} onLayout={onLayout} {...pan.panHandlers}>
      <View style={styles.track}>
        <View style={[styles.fill, { width: `${pct * 100}%` }]} />
      </View>
      <View style={[styles.knob, { left: knobX - 9 }]} />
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
