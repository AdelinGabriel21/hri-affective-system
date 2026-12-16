import { useRouter } from 'expo-router';
import { useEffect, useState } from 'react';
import { ScrollView, StyleSheet, Switch, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { Button } from '@/components/Button';
import { ConfirmDialog } from '@/components/ConfirmDialog';
import { DeveloperPanel } from '@/components/DeveloperPanel';
import { Pill } from '@/components/Pill';
import { useNow } from '@/components/useNow';
import { useScreenOn } from '@/components/useScreenOn';
import type { RobotState, SessionCommand, SessionState } from '@/mqtt/contract';
import { useHub } from '@/mqtt/HubProvider';
import { isHubAlive, isSessionRunning } from '@/mqtt/hubState';
import { BASELINE_SECONDS, baselineSecondsLeft } from '@/session/baseline';
import { interviewTypeName, ROBOT_STATE } from '@/session/labels';
import { colors } from '@/theme';

const HUB_TIMEOUT_MS = 5000;

export default function SessionScreen() {
  useScreenOn();
  const hub = useHub();
  const now = useNow();
  const router = useRouter();
  const insets = useSafeAreaInsets();

  const [developer, setDeveloper] = useState(false);
  const [confirmStop, setConfirmStop] = useState(false);
  const { pending, error, run } = useSessionCommand(hub.session, hub.send);

  const session = hub.session;
  const connected = hub.connection === 'connected';
  const robot = connected ? hub.robot : null;

  if (!session || !isSessionRunning(session)) {
    const finished = session?.phase === 'finished';
    return (
      <View style={[styles.screen, styles.center]}>
        <Text style={styles.title}>
          {finished ? 'Session finished' : session ? 'No session is running' : 'Waiting for the server'}
        </Text>
        {finished && <Text style={styles.text}>Well done. You can take off the sensors now.</Text>}
        {finished && session.session_id && (
          <View style={styles.card}>
            <Text style={styles.text}>Session ID</Text>
            <Text selectable style={styles.sessionId}>
              {session.session_id}
            </Text>
          </View>
        )}
        <Button label="Back to the start page" onPress={() => router.dismissTo('/')} />
      </View>
    );
  }

  return (
    <View style={styles.screen}>
      <ScrollView contentContainerStyle={styles.content}>
        <Text style={styles.type}>{interviewTypeName(session.interview_type)}</Text>

        {session.phase === 'baseline' ? (
          <Baseline secondsLeft={baselineSecondsLeft(hub.baselineStartedAt, now)} />
        ) : (
          <View style={styles.card}>
            <Text style={styles.progress}>{questionTitle(session)}</Text>
            <Text style={styles.title}>{session.question_text ?? 'Listen to the robot'}</Text>
            {session.question_text && <Text style={styles.text}>Answer out loud, in your own time.</Text>}
            <View style={styles.robot}>
              <Text style={styles.robotLabel}>Robot</Text>
              {robot ? (
                <Pill label={ROBOT_STATE[robot.state].label} tone={ROBOT_STATE[robot.state].tone} />
              ) : (
                <Pill label="Unknown" tone="neutral" />
              )}
            </View>
          </View>
        )}

        <View style={styles.card}>
          <View style={styles.toggle}>
            <Text style={styles.toggleLabel}>Developer view</Text>
            <Switch
              accessibilityLabel="Developer view"
              value={developer}
              onValueChange={setDeveloper}
              trackColor={{ true: colors.primary, false: colors.border }}
              thumbColor={colors.card}
            />
          </View>
          {developer && <DeveloperPanel affect={isHubAlive(hub, now) ? hub.affect : null} />}
        </View>
      </ScrollView>

      <View style={[styles.footer, { paddingBottom: insets.bottom + 16 }]}>
        {error && <Text style={styles.error}>{error}</Text>}
        {session.phase === 'interview' && (
          <Button
            label={nextLabel(session, robot?.state)}
            disabled={pending !== null || robot?.state !== 'idle'}
            onPress={() => run({ command: 'next_question' })}
          />
        )}
        <Button
          label={pending === 'stop' ? 'Stopping…' : 'Stop the session'}
          variant="danger"
          disabled={!connected || pending !== null}
          onPress={() => setConfirmStop(true)}
        />
      </View>

      <ConfirmDialog
        visible={confirmStop}
        title="Stop the session?"
        message="The interview ends for you and the robot. You can't continue it afterwards."
        cancelLabel="Keep going"
        confirmLabel="Stop the session"
        onCancel={() => setConfirmStop(false)}
        onConfirm={() => {
          setConfirmStop(false);
          run({ command: 'stop' });
        }}
      />
    </View>
  );
}

function questionTitle({ question_index, question_count }: SessionState): string {
  if (question_index === null) return 'Interview';
  return question_count === null ? `Question ${question_index + 1}` : `Question ${question_index + 1} of ${question_count}`;
}

/** The hub only accepts "next" while the robot is idle, so the button says why it has to wait. */
function nextLabel({ question_index, question_count }: SessionState, robot: RobotState | undefined): string {
  if (robot === undefined || robot === 'offline') return 'The robot is not connected';
  if (robot !== 'idle') return 'Wait for the robot';
  const last = question_index !== null && question_index + 1 === question_count;
  return last ? 'Finish the interview' : 'Next question';
}

/** Send a command and wait until the hub's session/state reflects it. */
function useSessionCommand(session: SessionState | null, send: (c: SessionCommand) => Promise<void>) {
  const [pending, setPending] = useState<SessionCommand['command'] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // question_text too: after the last question only the text changes (the robot says goodbye)
  const stateKey = `${session?.session_id}/${session?.phase}/${session?.question_index}/${session?.question_text}`;

  useEffect(() => setPending(null), [stateKey]);

  useEffect(() => {
    if (pending === null) return;
    const timer = setTimeout(() => {
      setPending(null);
      setError(pending === 'stop' ? 'The hub did not stop the session. Try again.' : 'The hub did not move to the next question.');
    }, HUB_TIMEOUT_MS);
    return () => clearTimeout(timer);
  }, [pending]);

  const run = async (command: SessionCommand) => {
    setError(null);
    setPending(command.command);
    try {
      await send(command);
    } catch (e) {
      setPending(null);
      setError(e instanceof Error ? e.message : 'Could not reach the server.');
    }
  };
  return { pending, error, run };
}

function Baseline({ secondsLeft }: { secondsLeft: number | null }) {
  const waiting = secondsLeft === null;
  const progress = waiting ? 0 : (BASELINE_SECONDS - secondsLeft) / BASELINE_SECONDS;
  return (
    <View style={[styles.card, styles.baseline]}>
      <Text style={styles.title}>{waiting ? 'Waiting for a sensor' : 'Sit still and breathe normally'}</Text>
      <Text style={styles.countdown}>{secondsLeft ?? BASELINE_SECONDS}</Text>
      <View style={styles.track}>
        <View style={[styles.fill, { width: `${progress * 100}%` }]} />
      </View>
      <Text style={[styles.text, { textAlign: 'center' }]}>
        {waiting
          ? 'The minute starts as soon as the armband, the headset or the camera sends data.'
          : secondsLeft === 0
            ? 'Almost done: the interview starts in a moment.'
            : 'We are measuring your resting values. The interview starts by itself afterwards.'}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  center: { justifyContent: 'center', padding: 24, gap: 16 },
  content: { padding: 16, gap: 12 },
  type: { fontSize: 15, fontWeight: '600', color: colors.muted },
  card: { backgroundColor: colors.card, borderWidth: 1, borderColor: colors.border, borderRadius: 16, padding: 20, gap: 12 },
  baseline: { alignItems: 'center', paddingVertical: 32 },
  title: { fontSize: 24, lineHeight: 30, fontWeight: '700', color: colors.text },
  text: { fontSize: 16, lineHeight: 23, color: colors.muted },
  progress: { fontSize: 15, fontWeight: '600', color: colors.primary },
  sessionId: { fontSize: 17, fontWeight: '600', color: colors.text },
  countdown: { fontSize: 88, lineHeight: 100, fontWeight: '700', color: colors.primary, fontVariant: ['tabular-nums'] },
  track: { alignSelf: 'stretch', height: 8, borderRadius: 4, backgroundColor: colors.neutralSoft, overflow: 'hidden' },
  fill: { height: 8, borderRadius: 4, backgroundColor: colors.primary },
  robot: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', borderTopWidth: 1, borderTopColor: colors.border, paddingTop: 14 },
  robotLabel: { fontSize: 16, fontWeight: '600', color: colors.text },
  toggle: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  toggleLabel: { fontSize: 15, color: colors.muted },
  footer: { paddingHorizontal: 16, paddingTop: 12, gap: 10 },
  error: { fontSize: 14, lineHeight: 20, color: colors.danger },
});
