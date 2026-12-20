import React, { useCallback, useState } from 'react';
import { View, Pressable, Alert, StyleSheet } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Text, ScreenScroll, Toggle, Slider, GradientTile, ErrorBanner, SERVER_ERROR } from '@/components';
import {
  Bell,
  Clock,
  Shoe,
  Ruler,
  Pause,
  RefreshCw,
  ChevronRight,
  CalendarPlus,
  CalendarRange,
  Watch,
  Dumbbell,
  Activity,
} from '@/components/icons';
import {
  addPeriodStart,
  deletePeriodStart,
  fetchAccounts,
  fetchCurrentShoe,
  type AccountService,
  fetchPeriodStarts,
  replaceShoe,
} from '@/api/server';
import { useServerData } from '@/api/useServerData';
import { anyFirstLoadFailed } from '@/api/serverLoadState';
import { TabHeader } from '@/features/TabHeader';
import { ConnectedAccountSheet } from '@/features/ConnectedAccountSheet';
import { connectionLabel } from '@/features/connectedAccounts';
import { PausePlanSheet } from '@/features/PausePlanSheet';
import { PeriodStartsSheet } from '@/features/PeriodStartsSheet';
import { lastStartLabel, loggedToday, savePeriodPick, startToMove } from '@/features/periodStarts';
import { ReminderTimeSheet } from '@/features/ReminderTimeSheet';
import { HeartRateSheet } from '@/features/HeartRateSheet';
import { ShoeSheet } from '@/features/ShoeSheet';
import { usePlanPause } from '@/features/usePlanPause';
import { useReminderPermissionNote } from '@/features/useReminderPermissionNote';
import { useServerChange } from '@/features/useServerChange';
import { useFocusOrForegroundEffect } from '@/features/useFocusOrForegroundEffect';
import { isoDate } from '@/state/dates';
import { useStore } from '@/state/store';
import { formatShoeDistance } from '@/state/units';
import { watchSyncStatus } from '@/state/watchSync';
import { centredColumn, colors, contentWidth, radius as radii, screenPadding } from '@/theme';

/** Settings — reminders · shoe threshold · pause · connections. */
export default function SettingsScreen() {
  const insets = useSafeAreaInsets();
  const { auth, settings, settingsLoaded, saveSettings, rereadSettingsIfOwed, signOut: endSession } = useStore();
  // A failed save's re-read that didn't reach the server: try again, so the switches show what the server holds.
  useFocusOrForegroundEffect(useCallback(() => rereadSettingsIfOwed(), [rereadSettingsIfOwed]));
  const { note: reminderNote, recheck: recheckReminderPermission } = useReminderPermissionNote(settings.dailyReminder);
  const { pause, busy: pausing } = usePlanPause();
  const [pauseOpen, setPauseOpen] = useState(false);
  const [timeOpen, setTimeOpen] = useState(false);
  const [heartRateOpen, setHeartRateOpen] = useState(false);
  const heartRate =
    settings.lthrBpm !== null && settings.maxHrBpm !== null
      ? { lthrBpm: settings.lthrBpm, maxHrBpm: settings.maxHrBpm }
      : null;
  // Blank until /me has loaded her saved pair (the row is inert till then too).
  let heartRateLabel = '';
  if (settingsLoaded) heartRateLabel = heartRate ? `${heartRate.lthrBpm} / ${heartRate.maxHrBpm} bpm` : 'Not set';
  // The shoe value while dragging; saved once on release.
  const [shoeDraft, setShoeDraft] = useState<number | null>(null);
  const shoeKm = shoeDraft ?? settings.shoeThresholdKm;
  // iOS's scroll can cancel a slider drag that drifts up or down: the page holds still while sliding.
  const [sliding, setSliding] = useState(false);
  const sync = watchSyncStatus(settings.corosSyncedAt, new Date(), settings.watchSyncPending);
  // Her period starts, newest first; null until loaded (the Cycle rows stay inert until then).
  const periodStarts = useServerData(fetchPeriodStarts);
  const starts = periodStarts.data?.starts ?? null;
  // shortcut: the phone's today, not the server's (her time zone): no reply Settings loads carries it. Differs only
  // when the phone is set to another time zone; upgrade by adding `today` to GET /period-starts.
  const today = isoDate(new Date());
  // A pick fixes her latest start only when it's in the sheet's two weeks; otherwise it logs a new one.
  const editingStart = starts ? startToMove(starts, today) : null;
  const [periodOpen, setPeriodOpen] = useState(false);
  const { run: changeStarts, busy: savingStart } = useServerChange(periodStarts.reload);
  const saveStart = (call: () => Promise<void>) => {
    setPeriodOpen(false);
    void changeStarts(
      call,
      "You've already logged that day.",
      "Couldn't save your period start. Try again.",
    );
  };
  const canLogToday = starts !== null && !loggedToday(starts, today) && !savingStart;
  // Her current pair; the Shoes row stays inert until it's loaded.
  const currentShoe = useServerData(fetchCurrentShoe);
  const [shoeOpen, setShoeOpen] = useState(false);
  const { run: changeShoe, busy: savingShoe } = useServerChange(currentShoe.reload);
  const saveShoe = (name: string, startingKm: number) => {
    setShoeOpen(false);
    const failed = "Couldn't save your shoes. Try again.";
    void changeShoe(
      async () => {
        await replaceShoe(name, startingKm);
      },
      failed,
      failed,
    );
  };

  // Which logins she has connected (never the logins); the rows stay inert until loaded.
  const accounts = useServerData(fetchAccounts);
  const [accountOpen, setAccountOpen] = useState<AccountService | null>(null);

  const signOut = () =>
    Alert.alert('Sign out?', 'You can sign back in any time.', [
      { text: 'Cancel', style: 'cancel' },
      // The root layout sends a signed-out tab back to Login.
      { text: 'Sign out', style: 'destructive', onPress: () => void endSession() },
    ]);

  return (
    <View style={styles.root}>
      <TabHeader title="Settings" columnWidth={contentWidth.page} />

      <ScreenScroll scrollEnabled={!sliding} contentContainerStyle={[styles.body, { paddingBottom: 100 + insets.bottom }]}>
        {/* Account */}
        <Pressable style={styles.account}>
          <GradientTile size={46} radius={23}>
            <Text variant="cardTitle" weight="700" color="onAccent">
              {auth.email.charAt(0).toUpperCase()}
            </Text>
          </GradientTile>
          <View style={styles.accountText}>
            <Text variant="cardTitle" weight="600">
              {auth.email}
            </Text>
          </View>
          <ChevronRight size={18} color={colors.textMuted} strokeWidth={2.2} />
        </Pressable>

        {/* Reminders */}
        <Group label="Reminders">
          <Row icon={<Bell size={20} color={colors.textSecondary} strokeWidth={1.8} />} label="Daily reminder" divider>
            <Toggle
              value={settings.dailyReminder}
              // Turning it on may have asked iOS: the note follows the answer.
              onValueChange={(v) => void saveSettings({ dailyReminder: v }).then(recheckReminderPermission)}
            />
          </Row>
          {reminderNote && (
            <Pressable
              style={[styles.row, styles.divider]}
              onPress={() => void reminderNote.onPress()}
              accessibilityRole="button"
            >
              <Text variant="bodySmall" weight="500" color="gold">
                {reminderNote.text}
              </Text>
            </Pressable>
          )}
          <Row
            icon={<Clock size={20} color={colors.textSecondary} strokeWidth={1.8} />}
            label="Reminder time"
            // Picking a time saves it, which would turn reminders on: only while the switch is on.
            onPress={settings.dailyReminder ? () => setTimeOpen(true) : undefined}
            dimmed={!settings.dailyReminder}
          >
            <Text variant="body" weight="500" color="textSecondary">
              {settings.reminderTime}
            </Text>
          </Row>
        </Group>

        {/* Training */}
        <Group label="Training">
          <View style={[styles.row, styles.divider]}>
            <View style={styles.sliderHead}>
              <View style={styles.rowLeft}>
                <Shoe size={20} color={colors.textSecondary} strokeWidth={1.7} />
                <Text variant="body" weight="500">
                  Shoe replacement
                </Text>
              </View>
              <Text variant="bodySmall" weight="600" color="accentCyan">
                {formatShoeDistance(shoeKm, settings.units)}
              </Text>
            </View>
            <Slider
              value={shoeKm}
              min={300}
              max={800}
              step={10}
              onChange={setShoeDraft}
              onSlidingStart={() => setSliding(true)}
              onSlidingEnd={() => setSliding(false)}
              onRelease={(v) => {
                setShoeDraft(null);
                void saveSettings({ shoeThresholdKm: v });
              }}
            />
          </View>
          <Row
            icon={<Shoe size={20} color={colors.textSecondary} strokeWidth={1.7} />}
            label="Shoes"
            onPress={currentShoe.data ? () => setShoeOpen(true) : undefined}
            divider
          >
            <Text variant="body" weight="500" color="textSecondary">
              {currentShoe.data ? (currentShoe.data.shoe?.name ?? 'Add') : ''}
            </Text>
          </Row>
          <Row
            icon={<Ruler size={20} color={colors.textSecondary} strokeWidth={1.8} />}
            label="Units"
            onPress={() => void saveSettings({ units: settings.units === 'km' ? 'mi' : 'km' })}
            divider
          >
            <Text variant="body" weight="500" color="textSecondary">
              {settings.units === 'km' ? 'Kilometres' : 'Miles'}
            </Text>
          </Row>
          <Row
            icon={<Activity size={20} color={colors.textSecondary} strokeWidth={1.8} />}
            label="Heart rate"
            // Inert and blank until /me has loaded her saved pair, so the sheet never opens on the empty defaults.
            onPress={settingsLoaded ? () => setHeartRateOpen(true) : undefined}
          >
            <Text variant="body" weight="500" color="textSecondary">
              {heartRateLabel}
            </Text>
          </Row>
        </Group>

        {anyFirstLoadFailed([currentShoe, periodStarts, accounts]) && (
          <ErrorBanner
            {...SERVER_ERROR}
            onRetry={() => {
              currentShoe.reload();
              periodStarts.reload();
              accounts.reload();
            }}
          />
        )}

        {/* Cycle: only the days her period started are saved. */}
        <Group label="Cycle">
          <Row
            icon={<CalendarPlus size={20} color={colors.textSecondary} strokeWidth={1.8} />}
            label="Period started today"
            onPress={canLogToday ? () => saveStart(() => addPeriodStart()) : undefined}
            dimmed={!canLogToday}
            divider
          >
            {starts && loggedToday(starts, today) && <Text variant="body" weight="500" color="textSecondary">Logged</Text>}
          </Row>
          <Row
            icon={<CalendarRange size={20} color={colors.textSecondary} strokeWidth={1.8} />}
            label="Last period start"
            onPress={starts ? () => setPeriodOpen(true) : undefined}
          >
            <Text variant="body" weight="500" color="textSecondary">
              {starts ? (lastStartLabel(starts, today) ?? 'Not logged') : ''}
            </Text>
          </Row>
        </Group>

        {/* Plan */}
        <Group label="Plan">
          <Row
            icon={<Pause size={20} color={colors.gold} fill={colors.gold} strokeWidth={0} />}
            label="Pause plan"
            onPress={() => setPauseOpen(true)}
            divider
          >
            <ChevronRight size={18} color={colors.textMuted} strokeWidth={2.2} />
          </Row>
          <Row icon={<RefreshCw size={20} color={colors.accentGreen} strokeWidth={1.8} />} label={`COROS · ${sync.label}`}>
            <View style={[styles.statusDot, sync.kind !== 'fresh' && styles.statusDotWarning]} />
          </Row>
        </Group>

        {/* Connected accounts: whether each login is saved, never the login. */}
        <Group label="Connected accounts">
          <Row
            icon={<Watch size={20} color={colors.textSecondary} strokeWidth={1.8} />}
            label="COROS"
            onPress={accounts.data ? () => setAccountOpen('coros') : undefined}
            divider
          >
            <Text variant="body" weight="500" color="textSecondary">
              {accounts.data ? connectionLabel(accounts.data.coros) : ''}
            </Text>
          </Row>
          <Row
            icon={<Dumbbell size={20} color={colors.textSecondary} strokeWidth={1.8} />}
            label="Speediance"
            onPress={accounts.data ? () => setAccountOpen('speediance') : undefined}
          >
            <Text variant="body" weight="500" color="textSecondary">
              {accounts.data ? connectionLabel(accounts.data.speediance) : ''}
            </Text>
          </Row>
        </Group>

        <Pressable style={styles.signOut} onPress={signOut}>
          <Text variant="body" weight="600" color="red">
            Sign out
          </Text>
        </Pressable>
      </ScreenScroll>

      <PausePlanSheet
        visible={pauseOpen}
        onDismiss={() => setPauseOpen(false)}
        busy={pausing}
        onConfirm={(d) => {
          setPauseOpen(false);
          void pause(d);
        }}
      />
      <PeriodStartsSheet
        visible={periodOpen}
        today={today}
        editing={editingStart?.date ?? null}
        onDismiss={() => setPeriodOpen(false)}
        onPick={(date) => saveStart(() => savePeriodPick(date, today))}
        onDelete={() => editingStart && saveStart(() => deletePeriodStart(editingStart.id))}
      />
      <HeartRateSheet
        visible={heartRateOpen}
        current={heartRate}
        onDismiss={() => setHeartRateOpen(false)}
        onSave={(pair) => {
          setHeartRateOpen(false);
          // Unchanged: nothing to send.
          if (pair.lthrBpm !== settings.lthrBpm || pair.maxHrBpm !== settings.maxHrBpm) void saveSettings(pair);
        }}
      />
      <ShoeSheet
        visible={shoeOpen}
        current={currentShoe.data?.shoe?.name ?? null}
        units={settings.units}
        busy={savingShoe}
        onDismiss={() => setShoeOpen(false)}
        onSave={saveShoe}
      />
      <ConnectedAccountSheet
        service={accountOpen}
        connected={accountOpen !== null && !!accounts.data?.[accountOpen].connected}
        onDismiss={() => setAccountOpen(null)}
        onSaved={() => {
          setAccountOpen(null);
          accounts.reload();
        }}
      />
      <ReminderTimeSheet
        visible={timeOpen}
        selected={settings.reminderTime}
        onDismiss={() => setTimeOpen(false)}
        onPick={(time) => {
          setTimeOpen(false);
          void saveSettings({ reminderTime: time });
        }}
      />
    </View>
  );
}

function Group({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <View style={styles.group}>
      <Text variant="overline" color="textMuted" style={styles.groupLabel}>
        {label}
      </Text>
      <View style={styles.groupCard}>{children}</View>
    </View>
  );
}

function Row({
  icon,
  label,
  children,
  onPress,
  divider,
  dimmed,
}: {
  icon: React.ReactNode;
  label: string;
  children?: React.ReactNode;
  onPress?: () => void;
  divider?: boolean;
  dimmed?: boolean;
}) {
  const Container = onPress ? Pressable : View;
  return (
    <Container
      onPress={onPress}
      style={[styles.row, styles.rowFlex, divider && styles.divider, dimmed && styles.dimmed]}
    >
      <View style={styles.rowLeft}>
        {icon}
        <Text variant="body" weight="500">
          {label}
        </Text>
      </View>
      {children}
    </Container>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  body: { paddingHorizontal: screenPadding.content, paddingTop: 16, gap: 20, ...centredColumn(contentWidth.page) },
  account: {
    backgroundColor: colors.card,
    borderRadius: radii.card,
    padding: 16,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 14,
  },
  accountText: { flex: 1 },
  group: { gap: 8 },
  groupLabel: { letterSpacing: 0.4, marginHorizontal: 4 },
  groupCard: { backgroundColor: colors.card, borderRadius: radii.card, overflow: 'hidden' },
  row: { paddingVertical: 15, paddingHorizontal: 16 },
  rowFlex: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  rowLeft: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  divider: { borderBottomWidth: 1, borderBottomColor: colors.stroke },
  dimmed: { opacity: 0.45 },
  sliderHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 12 },
  statusDot: { width: 9, height: 9, borderRadius: 5, backgroundColor: colors.accentGreen },
  statusDotWarning: { backgroundColor: colors.gold },
  signOut: { alignItems: 'center', paddingVertical: 6 },
});
