import React, { useMemo } from 'react';
import { Pressable, View, StyleSheet } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { Text } from '@/components';
import { ChevronRight, Dumbbell } from '@/components/icons';
import { fetchStrengthDay } from '@/api/server';
import { reloadFailed } from '@/api/serverLoadState';
import { useServerData } from '@/api/useServerData';
import { ActionRow } from '@/features/workout/ActionRow';
import { SkipSheet } from '@/features/workout/SkipSheet';
import { NO_EXERCISES_YET, strengthViewFromReply } from '@/features/workout/strengthView';
import { useStrengthActions } from '@/features/workout/useStrengthActions';
import { isGone, WorkoutListHeading, WorkoutPage, WorkoutPageLoading, WorkoutWhy } from '@/features/workout/WorkoutPage';
import { NumberedCard } from '@/features/workout/WorkoutSteps';
import { colors, screenPadding } from '@/theme';

/** Strength Detail: a strength day opened from Today or Plan (by id), with its exercises, Mark done and Skip. */
export default function StrengthDetail() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const result = useServerData(() => fetchStrengthDay(id));
  const { data, error, reload } = result;
  const view = useMemo(() => (data ? strengthViewFromReply(data) : null), [data]);
  // Skipped → back to the screen she came from, which reloads on focus. Done → the page reloads and says so.
  const { skip, markDone, busy } = useStrengthActions(id, () => router.back(), reload);

  if (!view || isGone(error)) {
    return <WorkoutPageLoading result={result} goneTitle="This strength day isn't in your plan any more" />;
  }

  return (
    <WorkoutPage
      view={view}
      onReloadFailed={reloadFailed(result) ? reload : undefined}
      sheet={<SkipSheet skip={skip} />}
    >
      <WorkoutWhy label="Why this day" why={view.why} />

      {view.canSkip || view.canMarkDone ? (
        <ActionRow
          onMarkDone={view.canMarkDone ? markDone : undefined}
          onSkip={view.canSkip ? skip.show : undefined}
          busy={busy}
        />
      ) : null}

      <WorkoutListHeading icon={Dumbbell} label={view.exercisesHeading} />
      <View style={styles.exercises}>
        {view.exercises.length ? (
          view.exercises.map((exercise, index) => {
            const card = (
              <NumberedCard key={index} index={index + 1}>
                <View style={styles.titleRow}>
                  <Text variant="bodySmall" weight="600" style={styles.load}>
                    {exercise.title}
                  </Text>
                  {exercise.exerciseId ? (
                    <ChevronRight size={16} color={colors.textSecondary} strokeWidth={2} />
                  ) : null}
                </View>
                {exercise.sets.map((set, i) => (
                  <View key={i} style={styles.setRow}>
                    <Text variant="meta" color="textSecondary" style={styles.load}>
                      {set.load}
                    </Text>
                    {set.rest ? (
                      <Text variant="meta" color="textSecondary">
                        {set.rest}
                      </Text>
                    ) : null}
                  </View>
                ))}
                {exercise.note ? (
                  <Text variant="meta" color="textSecondary" style={styles.note}>
                    {exercise.note}
                  </Text>
                ) : null}
              </NumberedCard>
            );
            // A done exercise opens its history; the plan's exercises stay plain.
            return exercise.exerciseId ? (
              <Pressable
                key={index}
                accessibilityRole="button"
                accessibilityLabel={`${exercise.title}: your history`}
                onPress={() => router.push(`/workout/exercise?id=${exercise.exerciseId}`)}
              >
                {card}
              </Pressable>
            ) : (
              card
            );
          })
        ) : (
          <Text variant="body" color="textSecondary">
            {NO_EXERCISES_YET}
          </Text>
        )}
      </View>
    </WorkoutPage>
  );
}

const styles = StyleSheet.create({
  exercises: { paddingHorizontal: screenPadding.content, marginTop: 10, gap: 10 },
  titleRow: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  setRow: { flexDirection: 'row', gap: 10, marginTop: 3 },
  load: { flex: 1 },
  note: { marginTop: 6 },
});
