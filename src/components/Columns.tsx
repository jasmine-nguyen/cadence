import React from 'react';
import { StyleSheet, View } from 'react-native';
import { spacing } from '@/theme';
import { useWideScreen } from './Screen';

interface ColumnsProps {
  main: React.ReactNode;
  side: React.ReactNode;
  /** Space between the cards inside each column, and between main and side when stacked. */
  gap?: number;
  /** Wide only: pushes the side column down to line its first card up with main's. */
  sideOffset?: number;
}

/**
 * Main beside side on a wide screen (the iPhone Duo's inner screen); main above side otherwise.
 * The view tree is the same in both modes (only styles switch), so folding never remounts anything.
 */
export function Columns({ main, side, gap = 0, sideOffset = 0 }: ColumnsProps) {
  const wide = useWideScreen();
  return (
    <View style={wide ? [styles.row, { gap: spacing.xl }] : { gap }}>
      <View style={[wide && styles.column, { gap }]}>{main}</View>
      <View style={[wide && styles.column, { gap }, wide && { paddingTop: sideOffset }]}>{side}</View>
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'flex-start' },
  column: { flex: 1 },
});
