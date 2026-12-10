import React from 'react';
import { StyleSheet, View } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { alpha, colors } from '@/theme';

const TINT_TOP = '#1e3a44';
const TINT_MIDDLE = '#22402f';

/**
 * The green-blue shading at the top of a detail page. Put it first inside the scroll content so it
 * scrolls away with the title. A vertical fade over the diagonal tint makes its whole bottom edge the
 * page colour, so no line shows where it ends.
 */
export function HeroGradient({ height, locations = [0, 0.55, 1] }: { height: number; locations?: number[] }) {
  return (
    <View pointerEvents="none" style={[styles.wrap, { height }]}>
      <LinearGradient
        colors={[TINT_TOP, TINT_MIDDLE, colors.bg]}
        locations={locations as [number, number, ...number[]]}
        start={{ x: 0.15, y: 0 }}
        end={{ x: 0.85, y: 1 }}
        style={StyleSheet.absoluteFill}
      />
      <LinearGradient
        colors={[alpha.bgClear, colors.bg]}
        locations={[0.4, 1]}
        start={{ x: 0, y: 0 }}
        end={{ x: 0, y: 1 }}
        style={StyleSheet.absoluteFill}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { position: 'absolute', top: 0, left: 0, right: 0 },
});
