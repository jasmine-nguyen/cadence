import React from 'react';
import { View, StyleSheet, StyleProp, ViewStyle } from 'react-native';
import { Text } from './Text';
import { Button } from './Button';
import { AlertTriangle, RefreshCw } from './icons';
import { colors, radius as radii, alpha } from '@/theme';

interface ErrorBannerProps {
  title: string;
  message: string;
  retryLabel: string;
  onRetry: () => void;
  style?: StyleProp<ViewStyle>;
}

/** Red-tinted error banner with a retry button, shown above whatever the screen still has. */
export function ErrorBanner({ title, message, retryLabel, onRetry, style }: ErrorBannerProps) {
  return (
    <View style={[styles.banner, style]}>
      <AlertTriangle size={22} color={colors.red} strokeWidth={1.9} style={styles.icon} />
      <View style={styles.body}>
        <Text variant="cardTitle" weight="600" style={styles.title}>
          {title}
        </Text>
        <Text variant="meta" color="textSecondary" style={styles.copy}>
          {message}
        </Text>
        <Button
          label={retryLabel}
          variant="destructive"
          full={false}
          onPress={onRetry}
          icon={<RefreshCw size={14} color={colors.onAccent} strokeWidth={2.2} />}
          style={styles.retryBtn}
        />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  banner: {
    flexDirection: 'row',
    gap: 13,
    alignItems: 'flex-start',
    backgroundColor: alpha.redBanner,
    borderWidth: 1,
    borderColor: alpha.redBorder,
    borderRadius: radii.card,
    padding: 16,
  },
  icon: { marginTop: 1 },
  body: { flex: 1 },
  title: { fontSize: 15 },
  copy: { marginTop: 3, lineHeight: 19 },
  retryBtn: { alignSelf: 'flex-start', marginTop: 12, paddingVertical: 9, paddingHorizontal: 16, borderRadius: 10 },
});
