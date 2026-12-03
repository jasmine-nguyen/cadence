import React from 'react';
import { View, Pressable, StyleSheet, StyleProp, ViewStyle } from 'react-native';
import { Text } from './Text';

/** A bottom sheet's top: a tinted icon tile, the title and its copy (one paragraph per string). */
export function SheetHeader({
  icon,
  tileColor,
  title,
  copy = [],
}: {
  icon: React.ReactNode;
  /** The tile's tint, e.g. `alpha.cyanTile`. */
  tileColor: string;
  title: string;
  copy?: string | string[];
}) {
  return (
    <>
      <View style={[styles.iconTile, { backgroundColor: tileColor }]}>{icon}</View>
      <Text variant="h2" style={styles.title}>
        {title}
      </Text>
      {(typeof copy === 'string' ? [copy] : copy).map((paragraph) => (
        <Text key={paragraph} variant="body" color="textSecondary" style={styles.copy}>
          {paragraph}
        </Text>
      ))}
    </>
  );
}

/** The quiet text button that closes a sheet without doing anything ("Never mind"). */
export function SheetDismiss({
  onPress,
  label = 'Never mind',
  style,
}: {
  onPress: () => void;
  label?: string;
  style?: StyleProp<ViewStyle>;
}) {
  return (
    <Pressable style={[styles.dismiss, style]} onPress={onPress} hitSlop={6}>
      <Text variant="body" weight="600" color="textSecondary">
        {label}
      </Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  iconTile: {
    width: 52,
    height: 52,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 16,
  },
  title: { fontSize: 23, marginBottom: 8 },
  copy: { marginBottom: 22 },
  dismiss: { alignItems: 'center', paddingVertical: 12 },
});
