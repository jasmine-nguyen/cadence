import React from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { Text } from './Text';
import { colors, radius as radii, alpha } from '@/theme';

type IconProps = { size: number; color: string; strokeWidth: number };

interface OptionCardProps {
  title: string;
  subtitle: string;
  selected: boolean;
  onPress: () => void;
  /** Drawn in a tile on the left; none for a text-only card. */
  Icon?: (p: IconProps) => React.ReactElement;
}

interface OptionCardsProps<T extends string> {
  options: readonly ({ value: T } & Pick<OptionCardProps, 'title' | 'subtitle' | 'Icon'>)[];
  value: T | undefined;
  onChange: (value: T) => void;
}

/** One answer in a pick-one list of cards (onboarding's goal and pace): cyan outline and fill when picked. */
export function OptionCard({ title, subtitle, selected, onPress, Icon }: OptionCardProps) {
  return (
    <Pressable
      accessibilityRole="radio"
      accessibilityState={{ selected }}
      onPress={onPress}
      style={({ pressed }) => [
        styles.card,
        selected ? styles.cardSelected : styles.cardIdle,
        pressed && styles.pressed,
      ]}
    >
      {Icon ? (
        <View style={[styles.iconTile, selected && styles.iconTileSelected]}>
          <Icon size={selected ? 24 : 22} color={selected ? colors.onAccent : colors.accentGreen} strokeWidth={2} />
        </View>
      ) : null}
      <View style={styles.text}>
        <Text variant="cardTitle" weight={selected ? '700' : '600'} style={styles.title}>
          {title}
        </Text>
        <Text variant="meta" color="textSecondary">
          {subtitle}
        </Text>
      </View>
    </Pressable>
  );
}

/** A pick-one list of `OptionCard`s. */
export function OptionCards<T extends string>({ options, value, onChange }: OptionCardsProps<T>) {
  return (
    <View style={styles.list}>
      {options.map(({ value: option, title, subtitle, Icon }) => (
        <OptionCard
          key={option}
          title={title}
          subtitle={subtitle}
          Icon={Icon}
          selected={value === option}
          onPress={() => onChange(option)}
        />
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  list: { gap: 11 },
  card: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 14,
    borderRadius: radii.card,
    padding: 16,
  },
  cardIdle: {
    borderWidth: 1,
    borderColor: colors.stroke,
  },
  cardSelected: {
    borderWidth: 1.5,
    borderColor: colors.accentCyan,
    backgroundColor: alpha.cyanFill,
  },
  iconTile: {
    width: 44,
    height: 44,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: colors.cardInset,
  },
  iconTileSelected: { backgroundColor: colors.accentCyan },
  text: { flex: 1 },
  title: { marginBottom: 2 },
  pressed: { opacity: 0.85 },
});
