import React, { useState } from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { Text, Button, TextField, Screen, ScreenScroll, BottomSheet, Toggle } from '@/components';
import { Smile, Meh, Frown, Check, Clock } from '@/components/icons';
import { FeedbackNextUp, loginRefused, postFeedback } from '@/api/server';
import { errorMessage } from '@/auth/cognito';
import { FELT_LABEL, hurtsCopy, nextUpLabel, savedCopy } from '@/features/feedback/feedbackView';
import { useStore } from '@/state/store';
import { FeltRating } from '@/state/types';
import { colors, radius as radii } from '@/theme';

const OPTIONS: {
  value: FeltRating;
  label: string;
  color: string;
  Icon: (p: { size: number; color: string; strokeWidth: number }) => React.ReactElement;
}[] = [
  { value: 'easy', label: 'Easy', color: colors.accentGreen, Icon: (p) => <Smile {...p} /> },
  { value: 'just_right', label: 'Just right', color: colors.accentCyan, Icon: (p) => <Meh {...p} /> },
  { value: 'hard', label: 'Hard', color: colors.gold, Icon: (p) => <Frown {...p} /> },
];

const NOTE_MAX_CHARS = 500; // the server's limit
/** The dev preview's next run (no workout id, so nothing is saved): a Friday, like the design. */
const PREVIEW_NEXT_UP: FeedbackNextUp = { date: '2026-11-27', title: 'Walk-Run', minutes: 26 };

/**
 * Post-Workout Feedback — prompt (bottom sheet) → saved confirmation. Skip saves nothing. A run's page passes what she
 * saved before (`felt`, `note`, `hurts` = '1'), as a save overwrites it.
 */
export default function Feedback() {
  const router = useRouter();
  const params = useLocalSearchParams<{ workoutId?: string; felt?: FeltRating; note?: string; hurts?: string }>();
  const { workoutId } = params;
  const { signOut } = useStore();
  const [felt, setFelt] = useState<FeltRating>(params.felt ?? 'just_right');
  const [note, setNote] = useState(params.note ?? '');
  const [hurts, setHurts] = useState(params.hurts === '1');
  // Off and never touched: she may have said it hurts before (Today doesn't pass it), so nothing is sent about it.
  const [hurtsTouched, setHurtsTouched] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Set once saved; its nextUp is null when no run is planned.
  const [saved, setSaved] = useState<{ nextUp: FeedbackNextUp | null } | null>(null);
  const [open, setOpen] = useState(true);
  const close = () => setOpen(false);

  const save = async () => {
    if (!workoutId) {
      setSaved({ nextUp: PREVIEW_NEXT_UP });
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const reply = await postFeedback(workoutId, felt, note.trim() || null, hurts || hurtsTouched ? hurts : undefined);
      setSaved({ nextUp: reply.nextUp });
    } catch (e) {
      // The root layout sends a signed-out route back to Login.
      if (loginRefused(e)) {
        await signOut();
        return;
      }
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  };

  if (saved) {
    const next = saved.nextUp ? nextUpLabel(saved.nextUp) : null;
    return (
      <Screen>
        <ScreenScroll centered contentContainerStyle={styles.savedWrap}>
          <View style={styles.successDisc}>
            <View style={styles.successInner}>
              <Check size={34} color={colors.onAccent} strokeWidth={2.6} />
            </View>
          </View>
          <Text variant="h1" center style={styles.savedTitle}>
            {hurts ? 'Logged — take it easy' : 'Logged — nice work'}
          </Text>
          <Text variant="body" color="textSecondary" center style={styles.savedCopy}>
            You marked this one{' '}
            <Text variant="body" weight="600" color="accentCyan">
              {FELT_LABEL[felt]}
            </Text>
            . {hurts ? hurtsCopy(saved.nextUp) : savedCopy(felt, saved.nextUp)}
          </Text>

          {next ? (
            <View style={styles.nextCard}>
              <View style={styles.nextTile}>
                <Clock size={20} color={colors.accentCyan} strokeWidth={1.9} />
              </View>
              <View>
                <Text variant="bodySmall" weight="600">
                  {next.heading}
                </Text>
                <Text variant="meta" color="textSecondary">
                  {next.detail}
                </Text>
              </View>
            </View>
          ) : null}

          <Button label="Done" onPress={() => router.back()} />
        </ScreenScroll>
      </Screen>
    );
  }

  return (
    // Closing slides the sheet away first; the route is left once it's gone.
    <BottomSheet visible={open} onDismiss={close} onClosed={() => router.back()}>
      <Text variant="h2" style={styles.title}>
        How did it feel?
      </Text>
      <Text variant="body" color="textSecondary" style={styles.copy}>
        One tap helps your coach set the right effort next time.
      </Text>

      <View style={styles.options}>
        {OPTIONS.map((o) => {
          const selected = felt === o.value;
          return (
            <Pressable
              key={o.value}
              onPress={() => setFelt(o.value)}
              style={[styles.option, selected ? styles.optionSelected : styles.optionIdle]}
            >
              <o.Icon size={34} color={o.color} strokeWidth={1.7} />
              <Text variant="bodySmall" weight={selected ? '700' : '600'} style={styles.optionLabel}>
                {o.label}
              </Text>
            </Pressable>
          );
        })}
      </View>

      <View style={styles.hurtsRow}>
        <View style={styles.hurtsText}>
          <Text variant="body" weight="600">
            Something hurts
          </Text>
          <Text variant="meta" color="textSecondary">
            Eases your hard and long runs for a few days.
          </Text>
        </View>
        <Toggle
          value={hurts}
          onValueChange={(on) => {
            setHurts(on);
            setHurtsTouched(true);
          }}
          accessibilityLabel="Something hurts"
        />
      </View>

      <TextField
        value={note}
        onChangeText={setNote}
        placeholder="Add a note (optional) — e.g. legs felt heavy at the start…"
        multiline
        maxLength={NOTE_MAX_CHARS}
        accessibilityLabel="Note"
        style={styles.noteField}
      />

      {error ? (
        <Text variant="bodySmall" color="red" center style={styles.error}>
          {error}
        </Text>
      ) : null}
      <Button label="Save feedback" onPress={save} loading={saving} style={styles.saveBtn} />
      <Pressable style={styles.skip} onPress={close} hitSlop={6}>
        <Text variant="body" weight="600" color="textSecondary">
          Skip
        </Text>
      </Pressable>
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  title: { fontSize: 23, marginBottom: 6 },
  copy: { marginBottom: 20 },
  options: { flexDirection: 'row', gap: 10, marginBottom: 20 },
  option: { flex: 1, borderRadius: radii.card, paddingVertical: 18, alignItems: 'center', gap: 8 },
  optionIdle: { borderWidth: 1, borderColor: colors.stroke },
  optionSelected: { borderWidth: 1.5, borderColor: colors.accentCyan, backgroundColor: 'rgba(42,195,222,0.1)' },
  optionLabel: { fontSize: 14 },
  hurtsRow: { flexDirection: 'row', alignItems: 'center', gap: 12, marginBottom: 20 },
  hurtsText: { flex: 1, gap: 2 },
  noteField: { marginBottom: 18 },
  error: { marginBottom: 12 },
  saveBtn: { borderRadius: 15, marginBottom: 4 },
  skip: { alignItems: 'center', paddingVertical: 12 },

  savedWrap: { alignItems: 'center', paddingHorizontal: 44 },
  successDisc: {
    width: 100,
    height: 100,
    borderRadius: 50,
    backgroundColor: 'rgba(158,206,106,0.15)',
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 28,
  },
  successInner: {
    width: 66,
    height: 66,
    borderRadius: 33,
    backgroundColor: colors.accentGreen,
    alignItems: 'center',
    justifyContent: 'center',
  },
  savedTitle: { fontSize: 26, marginBottom: 12 },
  savedCopy: { marginBottom: 34 },
  nextCard: {
    alignSelf: 'stretch',
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    backgroundColor: colors.card,
    borderRadius: radii.card,
    paddingVertical: 16,
    paddingHorizontal: 18,
    marginBottom: 26,
  },
  nextTile: {
    width: 40,
    height: 40,
    borderRadius: 11,
    backgroundColor: 'rgba(42,195,222,0.15)',
    alignItems: 'center',
    justifyContent: 'center',
  },
});
