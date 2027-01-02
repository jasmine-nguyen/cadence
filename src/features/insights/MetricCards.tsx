import React from 'react';
import { View, StyleSheet, StyleProp, ViewStyle } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { Text, SegmentedProgress } from '@/components';
import { Flame, ChevronUp, ChevronDown, Lock, Clock, Shoe } from '@/components/icons';
import { easyLockedNote, easyNote, readinessLabel } from '@/state/insights';
import type { DeltaDirection, EasyEffort, Recovery, ShoeView, Tone } from '@/state/insights';
import { colors, radius as radii, alpha } from '@/theme';
import type { ColorToken } from '@/theme';

type Consistency = { done: number; total: number; streak: number };

/** A change with its arrow: up green, down muted, none without an arrow. */
function Delta({ label, direction }: { label: string; direction: DeltaDirection }) {
  const color = direction === 'up' ? 'accentGreen' : 'textSecondary';
  const Arrow = direction === 'up' ? ChevronUp : direction === 'down' ? ChevronDown : null;
  return (
    <View style={styles.delta}>
      {Arrow ? <Arrow size={13} color={colors[color]} strokeWidth={2.4} /> : null}
      <Text variant="meta" weight="600" color={color}>
        {label}
      </Text>
    </View>
  );
}

/** Consistency — sessions done vs planned + week bar + streak pill (planned runs done in a row; hidden at 0). */
export function ConsistencyCard({ data }: { data: Consistency }) {
  return (
    <View style={styles.card}>
      <View style={styles.cardHead}>
        <Text variant="bodySmall" weight="600" color="textSecondary">
          Consistency
        </Text>
        {data.streak > 0 ? (
          <View style={styles.streak}>
            <Flame size={14} color={colors.gold} fill={colors.gold} strokeWidth={0} />
            <Text variant="meta" weight="700" color="gold">
              {data.streak}-run streak
            </Text>
          </View>
        ) : null}
      </View>
      <View style={styles.bigRow}>
        <Text style={styles.big}>
          {data.done}
          <Text variant="cardTitle" color="textMuted">{` / ${data.total}`}</Text>
        </Text>
        <Text variant="meta" weight="500" color="accentGreen" style={styles.bigCaption}>
          sessions this week
        </Text>
      </View>
      <SegmentedProgress
        total={data.total}
        filled={data.done}
        color={colors.accentGreen}
        height={7}
        gap={7}
        style={styles.bar}
      />
    </View>
  );
}

/** Consistency (building) — first session logged, no streak. */
export function ConsistencyBuildingCard({ data }: { data: Consistency }) {
  return (
    <View style={styles.card}>
      <Text variant="bodySmall" weight="600" color="textSecondary">
        Consistency
      </Text>
      <View style={styles.bigRow}>
        <Text style={styles.big}>
          {data.done}
          <Text variant="cardTitle" color="textMuted">{` / ${data.total}`}</Text>
        </Text>
        <Text variant="meta" weight="500" color="textSecondary" style={styles.bigCaption}>
          first session logged
        </Text>
      </View>
      <SegmentedProgress
        total={data.total}
        filled={data.done}
        color={colors.accentGreen}
        height={7}
        gap={7}
        style={styles.bar}
      />
    </View>
  );
}

/**
 * A row of bars, each 0..1 of the row's height, the last one green (the current period). Optional labels and
 * captions go under each bar, e.g. "30 Nov" and "2 sessions".
 */
export function Bars({
  heights,
  height = 26,
  labels,
  captions,
}: {
  heights: number[];
  height?: number;
  labels?: string[];
  captions?: string[];
}) {
  return (
    <View style={styles.miniBars}>
      {heights.map((h, i) => (
        <View key={i} style={styles.barColumn}>
          <View style={[styles.barTrack, { height }]}>
            <View
              style={[
                styles.miniBar,
                { height: `${h * 100}%`, backgroundColor: i === heights.length - 1 ? colors.accentGreen : colors.stroke },
              ]}
            />
          </View>
          {labels ? (
            <Text variant="meta" color="textSecondary" center numberOfLines={1} style={styles.barLabel}>
              {labels[i]}
            </Text>
          ) : null}
          {captions ? (
            <Text variant="meta" color="textMuted" center numberOfLines={1} style={styles.barLabel}>
              {captions[i]}
            </Text>
          ) : null}
        </View>
      ))}
    </View>
  );
}

export interface VolumeView {
  /** The number in her units ("5.0"); `unit` is "km" or "mi". */
  value: string;
  unit: string;
  delta: { label: string; direction: DeltaDirection };
  /** Two weeks ago, last week, this week, each 0..1. */
  bars: number[];
}

/**
 * Weekly volume + Easy effort (two-up). Null volume shows that half locked; Easy effort without a share says why
 * (`easyLockedNote`), unlocked, since with her heart-rate values it fills again on the next run.
 */
export function VolumeEasyRow({ volume, easy }: { volume: VolumeView | null; easy: EasyEffort }) {
  const note = easy.dataReady ? easyNote(easy.pct) : null;
  return (
    <View style={styles.twoUp}>
      {volume === null ? (
        <LockedCard title="Weekly volume" note="Unlocks after next run" style={styles.half} />
      ) : (
        <View style={[styles.card, styles.half]}>
          <Text variant="meta" weight="600" color="textSecondary">
            Weekly volume
          </Text>
          <Text style={styles.metricBig}>
            {volume.value}
            <Text variant="meta" color="textMuted" style={styles.unit}>{` ${volume.unit}`}</Text>
          </Text>
          <Delta {...volume.delta} />
          <Bars heights={volume.bars} />
        </View>
      )}

      <View style={[styles.card, styles.half]}>
        <Text variant="meta" weight="600" color="textSecondary">
          Easy effort
        </Text>
        {easy.dataReady && note ? (
          <>
            <Text style={styles.metricBig}>
              {easy.pct}
              <Text variant="meta" color="textMuted" style={styles.unit}>
                {' %'}
              </Text>
            </Text>
            <Text variant="meta" weight="500" color={TONE_STYLE[note.tone].text} style={styles.easyNote}>
              {note.label}
            </Text>
            <View style={styles.meterTrack}>
              <LinearGradient
                colors={[colors.accentGreen, colors.accentCyan]}
                start={{ x: 0, y: 0.5 }}
                end={{ x: 1, y: 0.5 }}
                style={[styles.meterFill, { width: `${easy.pct}%` }]}
              />
            </View>
          </>
        ) : (
          <Text variant="meta" color="textMuted" style={styles.easyNote}>
            {easyLockedNote(easy)}
          </Text>
        )}
        <Text variant="meta" color="textMuted" style={styles.caption}>
          by average heart rate
        </Text>
      </View>
    </View>
  );
}

const TONE_STYLE: Record<Tone, { text: ColorToken; fill: string }> = {
  good: { text: 'accentGreen', fill: alpha.greenFill },
  caution: { text: 'gold', fill: alpha.goldTile },
  muted: { text: 'textMuted', fill: colors.cardInset },
};

/** Recovery — readiness pill + resting HR and HRV from the watch. */
export function RecoveryCard({ data }: { data: Recovery }) {
  const pill = readinessLabel(data.readiness);
  const tone = TONE_STYLE[pill.tone];
  return (
    <View style={styles.card}>
      <View style={styles.cardHead}>
        <Text variant="bodySmall" weight="600" color="textSecondary">
          Recovery
        </Text>
        <View style={[styles.pill, { backgroundColor: tone.fill }]}>
          <Text variant="meta" weight="700" color={tone.text}>
            {pill.label}
          </Text>
        </View>
      </View>
      <View style={styles.recoveryRow}>
        <RecoveryStat label="Rest HR" value={data.restHr === null ? '—' : String(data.restHr)} />
        <View style={styles.hair} />
        <RecoveryStat label="HRV" value={data.hrv === null ? '—' : String(data.hrv)} />
      </View>
    </View>
  );
}

function RecoveryStat({ label, value }: { label: string; value: string }) {
  return (
    <View style={styles.recoveryStat}>
      <Text variant="meta" color="textMuted" style={styles.recoveryLabel}>
        {label}
      </Text>
      <Text variant="cardTitle" weight="700" style={styles.recoveryValue}>
        {value}
      </Text>
    </View>
  );
}

/** 5-min benchmark. */
export function BenchmarkCard({ data }: { data: { value: string; delta: string; direction: DeltaDirection } }) {
  return (
    <View style={styles.card}>
      <View style={styles.cardHead}>
        <Text variant="bodySmall" weight="600" color="textSecondary">
          5-min benchmark
        </Text>
        <Text variant="meta" color="textMuted">
          every 2 wks
        </Text>
      </View>
      <View style={styles.benchRow}>
        <Text style={styles.benchValue}>
          {data.value}
        </Text>
        <Delta label={data.delta} direction={data.direction} />
      </View>
    </View>
  );
}

/** Shoe mileage: `view` from `shoeCard` (bar, colour and text in her units). */
export function ShoeCard({ name, view }: { name: string; view: ShoeView }) {
  return (
    <View style={[styles.card, styles.shoeCard]}>
      <View style={styles.shoeTile}>
        <Shoe size={26} color={colors.accentCyan} strokeWidth={1.7} />
      </View>
      <View style={styles.shoeBody}>
        <Text variant="cardTitle" weight="600">
          {name}
        </Text>
        <View style={styles.shoeTrack}>
          <View
            style={[
              styles.shoeFill,
              {
                width: `${view.pct * 100}%`,
                backgroundColor: view.tone === 'caution' ? colors.gold : colors.accentGreen,
              },
            ]}
          />
        </View>
        <Text variant="meta" color="textSecondary">
          {view.label}
        </Text>
      </View>
    </View>
  );
}

/** Building info banner + a locked metric card. */
export function BuildingBanner() {
  return (
    <View style={styles.infoBanner}>
      <Clock size={22} color={colors.accentCyan} strokeWidth={1.9} style={styles.infoIcon} />
      <View style={styles.infoBody}>
        <Text variant="bodySmall" weight="600">
          Your insights are warming up
        </Text>
        <Text variant="meta" color="textSecondary" style={styles.infoCopy}>
          A couple more runs and these fill in with real trends. Here's what's coming.
        </Text>
      </View>
    </View>
  );
}

export function LockedCard({ title, note, style }: { title: string; note: string; style?: StyleProp<ViewStyle> }) {
  return (
    <View style={[styles.card, styles.lockedCard, style]}>
      <View style={styles.lockTile}>
        <Lock size={22} color={colors.textMuted} strokeWidth={1.8} />
      </View>
      <View style={styles.lockBody}>
        <Text variant="bodySmall" weight="600" color="textSecondary">
          {title}
        </Text>
        <Text variant="meta" color="textMuted" style={styles.lockNote}>
          {note}
        </Text>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    backgroundColor: colors.card,
    borderRadius: radii.card,
    paddingVertical: 16,
    paddingHorizontal: 18,
  },
  cardHead: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  streak: { flexDirection: 'row', alignItems: 'center', gap: 5 },
  bigRow: {
    flexDirection: 'row',
    alignItems: 'baseline',
    gap: 8,
    marginTop: 10,
  },
  big: { fontSize: 30, fontWeight: '700', color: colors.text },
  bigCaption: { marginBottom: 2 },
  bar: { marginTop: 12 },

  twoUp: { flexDirection: 'row', gap: 12 },
  half: { flex: 1 },
  metricBig: {
    fontSize: 24,
    fontWeight: '700',
    color: colors.text,
    marginTop: 8,
  },
  // Unit inside a big number: no fixed lineHeight, so it can't squeeze the number's line.
  unit: { fontSize: 14 },
  delta: { flexDirection: 'row', alignItems: 'center', gap: 4, marginTop: 6 },
  miniBars: {
    flexDirection: 'row',
    gap: 4,
    marginTop: 10,
  },
  barColumn: { flex: 1, gap: 4 },
  barTrack: { justifyContent: 'flex-end' },
  miniBar: { borderRadius: 3 },
  barLabel: { fontSize: 10 },
  easyNote: { marginTop: 6 },
  meterTrack: {
    height: 7,
    borderRadius: 4,
    backgroundColor: colors.stroke,
    marginTop: 14,
    overflow: 'hidden',
  },
  meterFill: { height: '100%', borderRadius: 4 },

  caption: { marginTop: 8, fontSize: 11 },
  pill: { borderRadius: 6, paddingVertical: 3, paddingHorizontal: 9 },
  recoveryRow: { flexDirection: 'row', marginTop: 14, alignItems: 'center' },
  recoveryStat: { flex: 1, alignItems: 'center' },
  recoveryLabel: { fontSize: 11 },
  recoveryValue: { fontSize: 18, marginTop: 3 },
  hair: { width: 1, alignSelf: 'stretch', backgroundColor: colors.stroke },

  benchValue: { fontSize: 26, fontWeight: '700' },
  benchRow: {
    flexDirection: 'row',
    alignItems: 'baseline',
    gap: 8,
    marginTop: 8,
  },

  shoeCard: { flexDirection: 'row', alignItems: 'center', gap: 14 },
  shoeTile: {
    width: 46,
    height: 46,
    borderRadius: 12,
    backgroundColor: colors.cardInset,
    alignItems: 'center',
    justifyContent: 'center',
  },
  shoeBody: { flex: 1 },
  shoeTrack: {
    height: 6,
    borderRadius: 3,
    backgroundColor: colors.stroke,
    marginVertical: 8,
    overflow: 'hidden',
  },
  shoeFill: { height: '100%', borderRadius: 3 },

  infoBanner: {
    flexDirection: 'row',
    gap: 13,
    alignItems: 'flex-start',
    backgroundColor: 'rgba(42,195,222,0.08)',
    borderWidth: 1,
    borderColor: 'rgba(42,195,222,0.3)',
    borderRadius: radii.card,
    padding: 18,
  },
  infoIcon: { marginTop: 1 },
  infoBody: { flex: 1 },
  infoCopy: { marginTop: 3, lineHeight: 19 },
  lockedCard: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 13,
    opacity: 0.6,
  },
  lockTile: {
    width: 42,
    height: 42,
    borderRadius: 11,
    backgroundColor: colors.cardInset,
    alignItems: 'center',
    justifyContent: 'center',
  },
  lockBody: { flex: 1 },
  lockNote: { marginTop: 2 },
});
