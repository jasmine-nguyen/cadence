import React from 'react';
import { View, StyleSheet } from 'react-native';
import {
  Screen,
  FooterScreen,
  Text,
  Button,
  BackButton,
  SegmentedProgress,
  useTopRightClearance,
} from '@/components';
import { screenPadding, spacing } from '@/theme';

const STEPS = 5;

interface OnboardingChromeProps {
  step: 1 | 2 | 3 | 4 | 5;
  title: string;
  subtitle: string;
  ctaLabel: string;
  ctaDisabled?: boolean;
  onContinue: () => void;
  onBack?: () => void;
  children: React.ReactNode;
}

/**
 * Shared onboarding chrome: back chevron + segmented progress bar, overline, title/subtitle,
 * scrollable body (with a "More below" button while there's more to see), and a bottom primary CTA
 * kept above the keyboard.
 */
export function OnboardingChrome({
  step,
  title,
  subtitle,
  ctaLabel,
  ctaDisabled,
  onContinue,
  onBack,
  children,
}: OnboardingChromeProps) {
  const clearance = useTopRightClearance();
  return (
    <Screen edges={['top', 'bottom']}>
      <FooterScreen
        moreBelowHint
        header={
          <View style={[styles.header, clearance]}>
            <BackButton onPress={onBack} />
            <SegmentedProgress total={STEPS} filled={step} style={styles.progress} />
          </View>
        }
        contentContainerStyle={styles.body}
        footer={
          <View style={styles.footer}>
            <Button label={ctaLabel} onPress={onContinue} disabled={ctaDisabled} />
          </View>
        }
      >
        <View style={clearance}>
          <Text variant="overline" color="textMuted">{`Step ${step} of ${STEPS}`}</Text>
          <Text variant="h1" style={styles.title}>
            {title}
          </Text>
          <Text variant="body" color="textSecondary">
            {subtitle}
          </Text>
        </View>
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
