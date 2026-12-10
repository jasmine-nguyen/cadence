import React from 'react';
import { StyleSheet, View } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { alpha, colors } from '@/theme';

// The diagonal green-blue tint.
const TINT_COLORS = ['#1e3a44', '#22402f', colors.bg] as const;
const TINT_LOCATIONS = [0, 0.55, 1] as const;
// The vertical fade on top of it, ending in the page colour.
const FADE_COLORS = [alpha.bgClear, colors.bg] as const;
const FADE_LOCATIONS = [0.4, 1] as const;
const DIAGONAL = { start: { x: 0.15, y: 0 }, end: { x: 0.85, y: 1 } };
const VERTICAL = { start: { x: 0, y: 0 }, end: { x: 0, y: 1 } };

/**
 * The green-blue shading at the top of a detail page. Put it first inside the scroll content so it
 * scrolls away with the title. A vertical fade over the diagonal tint makes its whole bottom edge the
 * page colour, so no line shows where it ends.
 */
export function HeroGradient({ height }: { height: number }) {
  return (
    <View pointerEvents="none" style={[styles.wrap, { height }]}>
      <LinearGradient
        colors={TINT_COLORS}
        locations={TINT_LOCATIONS}
        {...DIAGONAL}
        style={StyleSheet.absoluteFill}
      />
      <LinearGradient
        colors={FADE_COLORS}
        locations={FADE_LOCATIONS}
        {...VERTICAL}
        style={StyleSheet.absoluteFill}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { position: 'absolute', top: 0, left: 0, right: 0 },
});
