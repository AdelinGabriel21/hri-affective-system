import { useRouter } from 'expo-router';
import { useEffect, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { Button } from '@/components/Button';
import { useNow } from '@/components/useNow';
import { useHub } from '@/mqtt/HubProvider';
import { isHubAlive, isSessionRunning } from '@/mqtt/hubState';
import { INTERVIEW_TYPES } from '@/session/labels';
import { colors } from '@/theme';

const HUB_TIMEOUT_MS = 8000;

export default function StartScreen() {
  const hub = useHub();
  const now = useNow(1000);
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const [type, setType] = useState<string>(INTERVIEW_TYPES[0].id);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const alive = isHubAlive(hub, now);
  const running = isSessionRunning(hub.session);
  const noSensor = alive && hub.affect !== null && !Object.values(hub.affect.sources).includes('ok');

  // The start is confirmed by the hub's session/state, not by our own message having been sent
  useEffect(() => {
    if (!starting) return;
    if (running) {
      router.replace('/session');
      return;
    }
    const timer = setTimeout(() => {
      setStarting(false);
      setError('The hub did not start the session. Please try again.');
    }, HUB_TIMEOUT_MS);
    return () => clearTimeout(timer);
  }, [starting, running, router]);

  const start = async () => {
    setError(null);
    setStarting(true);
    try {
      // "adaptive" is the study condition; the user must not know it (assigned by the server from story B3 on)
      await hub.send({ command: 'start', interview_type: type, adaptive: true });
    } catch (e) {
      setStarting(false);
      setError(e instanceof Error ? e.message : 'Could not start the session.');
    }
  };

  let hint: string | null = null;
  if (running && !starting) hint = 'A session is already running. Stop it before starting a new one.';
  else if (!alive) hint = hub.connection === 'connected' ? 'The hub is not responding.' : 'Waiting for the connection.';
  else if (noSensor) hint = 'No sensor is sending data yet. The session can start, but the baseline waits for the first one.';

  return (
    <View style={styles.screen}>
      <ScrollView contentContainerStyle={styles.content}>
        <Text style={styles.heading}>Which interview do you want to practise?</Text>
        <View accessibilityRole="radiogroup" style={styles.options}>
          {INTERVIEW_TYPES.map((option) => {
            const selected = option.id === type;
            return (
              <Pressable
                key={option.id}
                accessibilityRole="radio"
                accessibilityState={{ checked: selected }}
                onPress={() => setType(option.id)}
                style={[styles.option, selected && styles.selected]}
              >
                <View style={[styles.radio, selected && { borderColor: colors.primary }]}>
                  {selected && <View style={styles.radioDot} />}
                </View>
                <View style={styles.optionText}>
                  <Text style={styles.optionName}>{option.name}</Text>
                  <Text style={styles.optionDescription}>{option.description}</Text>
                </View>
              </Pressable>
            );
          })}
        </View>
        <Text style={styles.info}>
          The session begins with one quiet minute: sit still and breathe normally while your resting values are measured.
        </Text>
      </ScrollView>

      <View style={[styles.footer, { paddingBottom: insets.bottom + 16 }]}>
        {error ? <Text style={styles.error}>{error}</Text> : hint && <Text style={styles.hint}>{hint}</Text>}
        <Button label={starting ? 'Starting…' : 'Start'} disabled={starting || running || !alive} onPress={start} />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  content: { padding: 16, gap: 16 },
  heading: { fontSize: 22, lineHeight: 28, fontWeight: '700', color: colors.text },
  options: { gap: 12 },
  option: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 14,
    backgroundColor: colors.card,
    borderWidth: 1.5,
    borderColor: colors.border,
    borderRadius: 14,
    padding: 16,
  },
  selected: { borderColor: colors.primary },
  radio: { width: 22, height: 22, borderRadius: 11, borderWidth: 2, borderColor: colors.muted, alignItems: 'center', justifyContent: 'center' },
  radioDot: { width: 11, height: 11, borderRadius: 6, backgroundColor: colors.primary },
  optionText: { flex: 1, gap: 2 },
  optionName: { fontSize: 16, fontWeight: '600', color: colors.text },
  optionDescription: { fontSize: 14, lineHeight: 19, color: colors.muted },
  info: { fontSize: 15, lineHeight: 22, color: colors.muted },
  footer: { paddingHorizontal: 16, paddingTop: 12, gap: 10 },
  hint: { fontSize: 14, lineHeight: 20, color: colors.warning },
  error: { fontSize: 14, lineHeight: 20, color: colors.danger },
});
