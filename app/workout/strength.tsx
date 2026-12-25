import React, { useMemo } from 'react';
import { View, StyleSheet } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { BriefingPanel, Text } from '@/components';
import { Dumbbell, Lightbulb } from '@/components/icons';
import { fetchStrengthDay } from '@/api/server';
import { reloadFailed } from '@/api/serverLoadState';
import { useServerData } from '@/api/useServerData';
import { ActionRow } from '@/features/workout/ActionRow';
import { SkipSheet } from '@/features/workout/SkipSheet';
import { NO_EXERCISES_YET, strengthViewFromReply } from '@/features/workout/strengthView';
import { useStrengthActions } from '@/features/workout/useStrengthActions';
import { isGone, WorkoutListHeading, WorkoutPage, WorkoutPageLoading } from '@/features/workout/WorkoutPage';
import { NumberedCard } from '@/features/workout/WorkoutSteps';
import { screenPadding } from '@/theme';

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
      {view.why ? (
        <BriefingPanel icon={Lightbulb} label="Why this day" surface="card" style={styles.why}>
          <Text variant="bodySmall">{view.why}</Text>
        </BriefingPanel>
      ) : null}

      {view.canSkip || view.canMarkDone ? (
        <ActionRow
          onMarkDone={view.canMarkDone ? markDone : undefined}
          onSkip={view.canSkip ? skip.show : undefined}
          busy={busy}
        />
      ) : null}

      <WorkoutListHeading icon={Dumbbell} label="Exercises" />
      <View style={styles.exercises}>
        {view.exercises.length ? (
          view.exercises.map((exercise, index) => (
            <NumberedCard key={index} index={index + 1}>
              <Text variant="bodySmall" weight="600">
                {exercise.title}
              </Text>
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
            </NumberedCard>
          ))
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
  why: { marginHorizontal: screenPadding.content, marginTop: 18 },
  exercises: { paddingHorizontal: screenPadding.content, marginTop: 10, gap: 10 },
  setRow: { flexDirection: 'row', gap: 10, marginTop: 3 },
  load: { flex: 1 },
});
