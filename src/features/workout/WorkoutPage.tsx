import React from 'react';
import { View, StyleSheet } from 'react-native';
import type { LucideIcon } from 'lucide-react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import {
  BriefingPanel,
  Text,
  BackButton,
  ScreenScroll,
  HeroGradient,
  ServerLoadState,
  ErrorBanner,
  SERVER_ERROR,
  useHeaderTopPadding,
  useTopRightClearance,
} from '@/components';
import { Lightbulb } from '@/components/icons';
import { ServerError } from '@/api/server';
import { centredColumn, colors, contentWidth, screenPadding } from '@/theme';

const GRADIENT_HEIGHT = 210;

/** What the top of a workout page says; a run's and a strength day's views extend it. */
export interface WorkoutHeader {
  weekLabel: string;
  /** "2 DEC 2026". */
  dateLabel: string;
  /** "WED". */
  weekdayLabel: string;
  title: string;
  meta: string;
  /** Under the title once it's over or on hold, e.g. "Skipped"; null for one still to come. */
  statusNote: string | null;
}

interface WorkoutPageProps {
  view: WorkoutHeader;
  /** Set when the latest reload failed: shows the server warning with Try again above the stale page. */
  onReloadFailed?: () => void;
  /** Below the title block, inside the scroll. */
  children: React.ReactNode;
  /** Outside the scroll: the skip sheet. */
  sheet: React.ReactNode;
}

interface WorkoutPageShellProps {
  /** Beside the back button, e.g. "Week 2". */
  topLabel?: string;
  onReloadFailed?: () => void;
  /** The title block, kept clear of the Duo's top-right badge. */
  heading: React.ReactNode;
  /** Below the title block, inside the scroll. */
  children: React.ReactNode;
  /** Outside the scroll. */
  sheet?: React.ReactNode;
}

/**
 * The shell every workout-style page shares (run, strength day, exercise history): the shaded top, back button,
 * reload warning and title block in a centred column, then `children`.
 */
export function WorkoutPageShell({ topLabel, onReloadFailed, heading, children, sheet }: WorkoutPageShellProps) {
  const insets = useSafeAreaInsets();
  const paddingTop = useHeaderTopPadding(8);
  const clearance = useTopRightClearance();
  return (
    <View style={styles.root}>
      <ScreenScroll contentContainerStyle={{ paddingTop, paddingBottom: insets.bottom + 32 }}>
        <HeroGradient height={GRADIENT_HEIGHT} />
        <View style={styles.column}>
          <View style={styles.topBar}>
            <View style={styles.topLeft}>
              <BackButton color={colors.text} />
              {topLabel ? (
                <Text variant="cardTitle" weight="700">
                  {topLabel}
                </Text>
              ) : null}
            </View>
          </View>

          {onReloadFailed ? (
            <ErrorBanner {...SERVER_ERROR} onRetry={onReloadFailed} style={styles.reloadBanner} />
          ) : null}

          <View style={[styles.titleBlock, clearance]}>{heading}</View>

          {children}
        </View>
      </ScreenScroll>
      {sheet}
    </View>
  );
}

/** The page a run and a strength day share: back button and week, date, title and status, then `children`. */
export function WorkoutPage({ view, onReloadFailed, children, sheet }: WorkoutPageProps) {
  return (
    <WorkoutPageShell
      topLabel={view.weekLabel}
      onReloadFailed={onReloadFailed}
      sheet={sheet}
      heading={
        <>
          <View style={styles.dateRow}>
            <Text variant="overline" weight="700" color="textSecondary" style={styles.dateText}>
              {view.dateLabel}
            </Text>
            <Text variant="overline" weight="700" color="accentCyan" style={styles.dateText}>
              {`  · ${view.weekdayLabel}`}
            </Text>
          </View>
          <Text variant="h1Large" style={styles.title}>
            {view.title}
          </Text>
          <Text variant="body" color="textSecondary">
            {view.meta}
          </Text>
          {view.statusNote ? (
            <Text variant="bodySmall" weight="600" color="textSecondary" style={styles.statusNote}>
              {view.statusNote}
            </Text>
          ) : null}
        </>
      }
    >
      {children}
    </WorkoutPageShell>
  );
}

/** The page's WHY line ("Why today", "Why this day") in a card, or nothing without one. */
export function WorkoutWhy({ label, why }: { label: string; why: string | null }) {
  return why ? (
    <BriefingPanel icon={Lightbulb} label={label} surface="card" style={styles.why}>
      <Text variant="bodySmall">{why}</Text>
    </BriefingPanel>
  ) : null;
}

/** The divider and heading ("Steps", "Exercises") above a page's list. */
export function WorkoutListHeading({ icon: Icon, label }: { icon: LucideIcon; label: string }) {
  return (
    <>
      <View style={styles.divider} />
      <View style={styles.listHead}>
        <Icon size={18} color={colors.text} strokeWidth={1.8} />
        <Text variant="cardTitle" weight="700">
          {label}
        </Text>
      </View>
    </>
  );
}

/** Replaced or removed since the last screen loaded: gone for good, so no Try again, even over stale data. */
export function isGone(error: unknown): boolean {
  return error instanceof ServerError && error.status === 404;
}

/** The page before there's anything to show: a spinner, an error with Try again, or `goneTitle` when it's gone. */
export function WorkoutPageLoading({
  result: { error, reload },
  goneTitle,
  goneMessage = 'Go back to see your plan.',
}: {
  result: { error: Error | null; reload: () => void };
  goneTitle: string;
  goneMessage?: string;
}) {
  const paddingTop = useHeaderTopPadding(8);
  return (
    <View style={[styles.root, { paddingTop }]}>
      <View style={styles.topBar}>
        <BackButton color={colors.text} />
      </View>
      <ServerLoadState
        state={isGone(error) ? 'empty' : error ? 'error' : 'loading'}
        onRetry={reload}
        empty={{ title: goneTitle, message: goneMessage, titleVariant: 'h2' }}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  why: { marginHorizontal: screenPadding.content, marginTop: 18 },
  root: { flex: 1, backgroundColor: colors.bg },
  // The page's content: full width on a phone, a centred column on the Duo's inner screen (the shading stays full width).
  column: centredColumn(contentWidth.page),
  topBar: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingHorizontal: 22,
    paddingTop: 12,
  },
  topLeft: { flexDirection: 'row', alignItems: 'center', gap: 14 },
  reloadBanner: { marginHorizontal: screenPadding.content, marginTop: 16 },
  titleBlock: { paddingHorizontal: 22, paddingTop: 22 },
  dateRow: { flexDirection: 'row', alignItems: 'center' },
  dateText: { letterSpacing: 0.4 },
  title: { marginTop: 8, marginBottom: 2 },
  statusNote: { marginTop: 6 },
  divider: { height: 1, backgroundColor: colors.stroke, marginHorizontal: screenPadding.content, marginTop: 18 },
  listHead: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 9,
    paddingHorizontal: screenPadding.content,
    marginTop: 18,
  },
});
