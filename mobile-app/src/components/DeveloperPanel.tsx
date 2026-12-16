import { StyleSheet, Text, View } from 'react-native';

import type { AffectLabel, AffectState } from '@/mqtt/contract';
import { SENSORS, SOURCE_STATUS } from '@/session/labels';
import { colors, tones, type Tone } from '@/theme';
import { Pill } from './Pill';

const LABEL_TONE: Record<AffectLabel, Tone> = { calm: 'good', neutral: 'neutral', stressed: 'bad', unknown: 'neutral' };

const signed = (x: number | null) => (x === null ? '–' : (x >= 0 ? '+' : '−') + Math.abs(x).toFixed(2));

/** Live affect/state for demos. Never shown by default: seeing your own stress changes it. */
export function DeveloperPanel({ affect }: { affect: AffectState | null }) {
  if (!affect) return <Text style={styles.empty}>No live data: the hub is not responding.</Text>;
  const { stress, label } = affect;
  const tone = LABEL_TONE[label];
  return (
    <View style={styles.panel}>
      <View style={styles.row}>
        <Text style={styles.stress}>Stress {stress === null ? '–' : stress.toFixed(2)}</Text>
        <Pill label={label} tone={tone} />
      </View>
      <View style={styles.track}>
        <View style={[styles.fill, { width: `${Math.min(1, Math.max(0, stress ?? 0)) * 100}%`, backgroundColor: tones[tone].text }]} />
      </View>
      <Text style={styles.values}>
        Valence {signed(affect.valence)}   Arousal {signed(affect.arousal)}
      </Text>
      <Text style={styles.sources}>
        {SENSORS.map(({ id, name }) => `${name}: ${SOURCE_STATUS[affect.sources[id]].label}`).join('  ·  ')}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  panel: { gap: 10 },
  row: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  stress: { fontSize: 20, fontWeight: '700', color: colors.text, fontVariant: ['tabular-nums'] },
  track: { height: 10, borderRadius: 5, backgroundColor: colors.neutralSoft, overflow: 'hidden' },
  fill: { height: 10, borderRadius: 5 },
  values: { fontSize: 15, color: colors.text, fontVariant: ['tabular-nums'] },
  sources: { fontSize: 13, lineHeight: 18, color: colors.muted },
  empty: { fontSize: 14, color: colors.muted },
});
