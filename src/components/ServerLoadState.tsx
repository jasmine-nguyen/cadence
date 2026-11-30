import React from 'react';
import { View, StyleSheet, ActivityIndicator, StyleProp, ViewStyle } from 'react-native';
import { Text } from './Text';
import { Button } from './Button';
import type { LoadState } from '@/api/serverLoadState';
import { colors } from '@/theme';

/** The server couldn't be reached: one wording for every screen that loads from it. */
export const SERVER_ERROR = {
  title: "Couldn't reach Cadence",
  message: 'Check your connection and try again.',
  retryLabel: 'Try again',
};

interface EmptyView {
  title: string;
  message: string;
  titleVariant?: 'h1' | 'h2';
  icon?: React.ReactNode;
  action?: { label: string; onPress: () => void };
}

interface ServerLoadStateProps {
  state: Exclude<LoadState, 'ready'>;
  onRetry?: () => void;
  empty?: EmptyView;
  style?: StyleProp<ViewStyle>;
}

/** A screen's loading spinner, server error (with Try again) or empty message, centred. */
export function ServerLoadState({ state, onRetry, empty, style }: ServerLoadStateProps) {
  let content: React.ReactNode = null;
  if (state === 'loading') {
    content = <ActivityIndicator color={colors.textSecondary} />;
  } else if (state === 'error') {
    content = (
      <>
        <Text variant="h2" center style={styles.title}>
          {SERVER_ERROR.title}
        </Text>
        <Text variant="body" color="textSecondary" center style={styles.message}>
          {SERVER_ERROR.message}
        </Text>
        <Button label={SERVER_ERROR.retryLabel} full={false} onPress={onRetry} style={styles.action} />
      </>
    );
  } else if (empty) {
    const variant = empty.titleVariant ?? 'h1';
    content = (
      <>
        {empty.icon ? <View style={styles.icon}>{empty.icon}</View> : null}
        <Text variant={variant} center style={[styles.title, variant === 'h1' && styles.h1]}>
          {empty.title}
        </Text>
        <Text variant="body" color="textSecondary" center style={empty.action && styles.message}>
          {empty.message}
        </Text>
        {empty.action ? (
          <Button label={empty.action.label} full={false} onPress={empty.action.onPress} style={styles.action} />
        ) : null}
      </>
    );
  }
  return <View style={[styles.wrap, style]}>{content}</View>;
}

const styles = StyleSheet.create({
  wrap: { flex: 1, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 44 },
  icon: { marginBottom: 26 },
  title: { marginBottom: 12 },
  h1: { fontSize: 24 },
  message: { marginBottom: 30 },
  action: { paddingHorizontal: 34 },
});
