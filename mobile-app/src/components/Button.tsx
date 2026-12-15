import { Pressable, StyleSheet, Text } from 'react-native';

import { colors } from '@/theme';

interface Props {
  label: string;
  onPress: () => void;
  variant?: 'primary' | 'secondary' | 'danger';
  disabled?: boolean;
}

export function Button({ label, onPress, variant = 'primary', disabled = false }: Props) {
  const filled = variant === 'primary';
  return (
    <Pressable
      accessibilityRole="button"
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [
        styles.button,
        filled ? styles.primary : styles.outlined,
        variant === 'danger' && { borderColor: colors.danger },
        pressed && { opacity: 0.7 },
        disabled && { opacity: 0.4 },
      ]}
    >
      <Text style={[styles.label, { color: filled ? colors.onPrimary : variant === 'danger' ? colors.danger : colors.primary }]}>
        {label}
      </Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  button: { minHeight: 52, borderRadius: 12, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 20 },
  primary: { backgroundColor: colors.primary },
  outlined: { borderWidth: 1.5, borderColor: colors.primary, backgroundColor: colors.card },
  label: { fontSize: 16, fontWeight: '600' },
});
