import React from 'react';
import { View, StyleSheet } from 'react-native';
import { Screen, FooterScreen, Text, Button, BackButton, SegmentedProgress } from '@/components';
import { screenPadding, spacing } from '@/theme';

interface OnboardingChromeProps {
  step: 1 | 2 | 3;
  title: string;
  subtitle: string;
  ctaLabel: string;
  onContinue: () => void;
  onBack?: () => void;
  children: React.ReactNode;
}

/**
 * Shared onboarding chrome: back chevron + 3-segment progress bar, overline,
 * title/subtitle, scrollable body, and a bottom primary CTA kept above the keyboard.
 */
export function OnboardingChrome({
  step,
  title,
  subtitle,
  ctaLabel,
  onContinue,
  onBack,
  children,
}: OnboardingChromeProps) {
  return (
    <Screen edges={['top', 'bottom']}>
      <FooterScreen
        header={
          <View style={styles.header}>
            <BackButton onPress={onBack} />
            <SegmentedProgress total={3} filled={step} style={styles.progress} />
          </View>
        }
        contentContainerStyle={styles.body}
        footer={
          <View style={styles.footer}>
            <Button label={ctaLabel} onPress={onContinue} />
          </View>
        }
      >
        <Text variant="overline" color="textMuted">{`Step ${step} of 3`}</Text>
        <Text variant="h1" style={styles.title}>
          {title}
        </Text>
        <Text variant="body" color="textSecondary">
          {subtitle}
        </Text>
        <View style={styles.content}>{children}</View>
      </FooterScreen>
    </Screen>
  );
}

const styles = StyleSheet.create({
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 16,
    paddingHorizontal: screenPadding.form,
    paddingTop: 14,
    paddingBottom: 2,
  },
  progress: { flex: 1 },
  body: {
    paddingHorizontal: screenPadding.form,
    paddingTop: spacing.xxl,
    paddingBottom: spacing.xl,
  },
  title: { marginTop: 10, marginBottom: 6 },
  content: { marginTop: spacing.xxl },
  // Screen's bottom edge already clears the home bar.
  footer: {
    paddingHorizontal: screenPadding.form,
    paddingTop: 12,
    paddingBottom: 12,
  },
});
