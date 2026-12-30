import React, { useState } from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { Text, Button, TextField, Screen, ScreenScroll, BottomSheet, Toggle } from '@/components';
import { Check, Clock } from '@/components/icons';
import { FeedbackNextUp, loginRefused, postFeedback } from '@/api/server';
import { errorMessage } from '@/auth/cognito';
import { EFFORT_OPTIONS, effortLabel, hurtsCopy, nextUpLabel, savedCopy } from '@/features/feedback/feedbackView';
import { useStore } from '@/state/store';
import { EffortRating } from '@/state/types';
import { colors, radius as radii } from '@/theme';

const NOTE_MAX_CHARS = 500; // the server's limit
/** The dev preview's next run (no workout id, so nothing is saved): a Friday, like the design. */
const PREVIEW_NEXT_UP: FeedbackNextUp = { date: '2026-11-27', title: 'Walk-Run', minutes: 26 };

/**
 * Post-Workout Feedback — prompt (bottom sheet) → saved confirmation. Skip saves nothing. A run's page passes what she
 * saved before (`effortRating`, `note`, `hurts` = '1'), as a save overwrites it.
 */
export default function Feedback() {
  const router = useRouter();
  const params = useLocalSearchParams<{ workoutId?: string; effortRating?: EffortRating; note?: string; hurts?: string }>();
  const { workoutId } = params;
  const { signOut } = useStore();
  const [rating, setRating] = useState<EffortRating>(params.effortRating ?? 'moderate');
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
      const reply = await postFeedback(workoutId, rating, note.trim() || null, hurts || hurtsTouched ? hurts : undefined);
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
              {effortLabel(rating).toLowerCase()}
            </Text>
            . {hurts ? hurtsCopy(saved.nextUp) : savedCopy(rating, saved.nextUp)}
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

      {/* The watch's five steps as plain emoji; only the picked one's label shows, as on the watch. */}
      <View style={styles.options}>
        {EFFORT_OPTIONS.map((o) => {
          const selected = rating === o.value;
          return (
            <Pressable
              key={o.value}
              onPress={() => setRating(o.value)}
              accessibilityRole="button"
              accessibilityLabel={o.label}
              accessibilityState={{ selected }}
              style={styles.option}
            >
              <Text style={[styles.emoji, !selected && styles.emojiIdle]}>{o.emoji}</Text>
            </Pressable>
          );
        })}
      </View>
      <Text variant="body" weight="600" color="accentCyan" center style={styles.pickedLabel}>
        {effortLabel(rating)}
      </Text>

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
  options: { flexDirection: 'row', marginBottom: 6 },
  // At least 44 pt to tap, with no box around it.
  option: { flex: 1, minHeight: 56, alignItems: 'center', justifyContent: 'center' },
  emoji: { fontSize: 38, lineHeight: 46 },
  emojiIdle: { opacity: 0.35, transform: [{ scale: 0.85 }] },
  pickedLabel: { marginBottom: 20 },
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
