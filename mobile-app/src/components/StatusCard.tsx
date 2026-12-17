import { Pressable, StyleSheet, Text, View } from 'react-native';

import { colors, type Tone } from '@/theme';
import { Pill } from './Pill';

interface Props {
  name: string;
  detail: string;
  status: string;
  tone: Tone;
  action?: { label: string; onPress: () => void };
}

export function StatusCard({ name, detail, status, tone, action }: Props) {
  return (
    <View style={styles.card}>
      <View style={styles.text}>
        <Text style={styles.name}>{name}</Text>
        <Text style={styles.detail}>{detail}</Text>
        {action && (
          <Pressable accessibilityRole="button" hitSlop={12} onPress={action.onPress} style={styles.action}>
            <Text style={styles.actionLabel}>{action.label}</Text>
          </Pressable>
        )}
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
  action: { alignSelf: 'flex-start', paddingTop: 8 },
  actionLabel: { fontSize: 15, fontWeight: '600', color: colors.primary },
});
