import React from 'react';
import { View, StyleSheet, ViewStyle, StyleProp } from 'react-native';
import { BriefingPanel, Text } from '@/components';
import { MessageCircle } from '@/components/icons';
import type { RunGuidance } from './runTarget';

/** "How it should feel": the beginner tips (`runGuidance`) on Today's card and Workout Detail; Workout Detail also
 * shows the no-heart-rate note (`showNote`). */
export function RunFeelGuidance({
  guidance,
  showNote = false,
  surface,
  style,
}: {
  guidance: RunGuidance;
  showNote?: boolean;
  surface?: 'card' | 'cardInsetDeep';
  style?: StyleProp<ViewStyle>;
}) {
  return (
    <BriefingPanel icon={MessageCircle} label="How it should feel" surface={surface} style={style}>
      <View style={styles.tips}>
        {guidance.tips.map((tip) => (
          <Text key={tip} variant="bodySmall">
            {tip}
          </Text>
        ))}
      </View>
      {showNote && guidance.note ? (
        <Text variant="meta" color="textSecondary" style={styles.note}>
          {guidance.note}
        </Text>
      ) : null}
    </BriefingPanel>
  );
}

const styles = StyleSheet.create({
  tips: { gap: 6 },
  note: { marginTop: 10 },
});
