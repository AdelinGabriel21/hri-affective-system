import { StyleSheet, Text, View } from 'react-native';

import { colors, type Tone } from '@/theme';
import { Pill } from './Pill';

interface Props {
  name: string;
  detail: string;
  status: string;
  tone: Tone;
}

export function StatusCard({ name, detail, status, tone }: Props) {
  return (
    <View style={styles.card}>
      <View style={styles.text}>
        <Text style={styles.name}>{name}</Text>
        <Text style={styles.detail}>{detail}</Text>
      </View>
      <Pill label={status} tone={tone} />
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    backgroundColor: colors.card,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 14,
    padding: 16,
  },
  text: { flex: 1, gap: 2 },
  name: { fontSize: 16, fontWeight: '600', color: colors.text },
  detail: { fontSize: 13, lineHeight: 18, color: colors.muted },
});
