import { useRouter } from 'expo-router';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { Button } from '@/components/Button';
import { PolarCard } from '@/components/PolarCard';
import { StatusCard } from '@/components/StatusCard';
import { useNow } from '@/components/useNow';
import { useHub } from '@/mqtt/HubProvider';
import { isHubAlive, isSessionRunning } from '@/mqtt/hubState';
import { PHASE, ROBOT_STATE, SENSORS, SOURCE_STATUS } from '@/session/labels';
import { colors, type Tone } from '@/theme';

const UNKNOWN: { status: string; tone: Tone } = { status: 'Unknown', tone: 'neutral' };

export default function HomeScreen() {
  const hub = useHub();
  const now = useNow(1000);
  const router = useRouter();
  const insets = useSafeAreaInsets();

  const connected = hub.connection === 'connected';
  const alive = isHubAlive(hub, now);
  const running = isSessionRunning(hub.session);
  const phase = hub.session && PHASE[hub.session.phase];

  // Old values must not look live: without a connection or a running hub, every status is "unknown"
  const whyUnknown = connected ? 'The hub is not responding' : 'Waiting for the connection';

  return (
    <View style={styles.screen}>
      <ScrollView contentContainerStyle={styles.content}>
        <View style={styles.session}>
          <Text style={styles.sessionTitle}>{phase?.title ?? 'Waiting for the server'}</Text>
          <Text style={styles.sessionDetail}>
            {phase?.detail ?? 'The session status appears as soon as the app is connected.'}
          </Text>
        </View>

        <Text style={styles.heading}>System</Text>
        {SENSORS.map(({ id, name, noSignal }) => {
          const source = alive ? hub.affect?.sources[id] : undefined;
          if (id === 'polar') return <PolarCard key={id} name={name} hubStatus={source} whyUnknown={whyUnknown} />;
          if (!source) return <StatusCard key={id} name={name} detail={whyUnknown} {...UNKNOWN} />;
          const { label, detail, tone } = SOURCE_STATUS[source];
          return (
            <StatusCard key={id} name={name} detail={source === 'no_signal' ? noSignal : detail} status={label} tone={tone} />
          );
        })}
        {connected && hub.robot ? (
          <StatusCard
            name="Robot"
            detail={ROBOT_STATE[hub.robot.state].detail}
            status={ROBOT_STATE[hub.robot.state].label}
            tone={ROBOT_STATE[hub.robot.state].tone}
          />
        ) : (
          <StatusCard name="Robot" detail={connected ? 'It has not reported yet' : whyUnknown} {...UNKNOWN} />
        )}
      </ScrollView>

      <View style={[styles.footer, { paddingBottom: insets.bottom + 16 }]}>
        {running ? (
          <Button label="Open the running session" onPress={() => router.push('/session')} />
        ) : (
          <Button label="Start a session" disabled={!connected} onPress={() => router.push('/start')} />
        )}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  content: { padding: 16, gap: 12 },
  session: { backgroundColor: colors.primary, borderRadius: 16, padding: 20, gap: 6, marginBottom: 8 },
  sessionTitle: { fontSize: 22, fontWeight: '700', color: colors.onPrimary },
  sessionDetail: { fontSize: 15, lineHeight: 21, color: '#D7EBEE' },
  heading: { fontSize: 17, fontWeight: '700', color: colors.text },
  footer: { paddingHorizontal: 16, paddingTop: 12 },
});
