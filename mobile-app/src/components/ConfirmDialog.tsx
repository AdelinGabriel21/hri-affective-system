import { Modal, StyleSheet, Text, View } from 'react-native';

import { colors } from '@/theme';
import { Button } from './Button';

interface Props {
  visible: boolean;
  title: string;
  message: string;
  confirmLabel: string;
  cancelLabel: string;
  onConfirm: () => void;
  onCancel: () => void;
}

export function ConfirmDialog({ visible, title, message, confirmLabel, cancelLabel, onConfirm, onCancel }: Props) {
  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onCancel}>
      <View style={styles.backdrop}>
        <View style={styles.dialog}>
          <Text style={styles.title}>{title}</Text>
          <Text style={styles.message}>{message}</Text>
          <Button label={cancelLabel} onPress={onCancel} />
          <Button label={confirmLabel} variant="danger" onPress={onConfirm} />
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: 'center', padding: 24, backgroundColor: 'rgba(19, 38, 45, 0.55)' },
  dialog: { backgroundColor: colors.card, borderRadius: 16, padding: 20, gap: 12, width: '100%', maxWidth: 420, alignSelf: 'center' },
  title: { fontSize: 20, fontWeight: '700', color: colors.text },
  message: { fontSize: 15, lineHeight: 22, color: colors.muted, marginBottom: 4 },
});
