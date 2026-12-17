import type { SourceStatus } from '@/mqtt/contract';
import type { ConnectionPhase } from '@/sensors/polar/connectionTypes';
import { usePolar } from '@/sensors/polar/PolarProvider';
import type { PolarPacket } from '@/sensors/polar/polarState';
import { SOURCE_STATUS } from '@/session/labels';
import type { Tone } from '@/theme';
import { StatusCard } from './StatusCard';

interface Props {
  name: string;
  /** What the hub receives on telemetry/polar, from this phone or another device */
  hubStatus: SourceStatus | undefined;
  whyUnknown: string;
}

const BUSY: Record<Exclude<ConnectionPhase, 'off' | 'connected'>, { status: string; detail: string; tone: Tone }> = {
  bluetooth_off: { status: 'Bluetooth off', detail: 'Turn on Bluetooth on this phone', tone: 'bad' },
  searching: { status: 'Searching', detail: 'Looking for a Polar armband nearby', tone: 'warning' },
  connecting: { status: 'Connecting', detail: 'Connecting to the armband', tone: 'warning' },
  reconnecting: { status: 'Reconnecting', detail: 'Connection lost, trying again', tone: 'warning' },
};

/** The Polar can be connected to this phone, or to a laptop: then the card shows what the hub receives. */
export function PolarCard({ name, hubStatus, whyUnknown }: Props) {
  const { phase, deviceName, packet, charging, error, connect, disconnect } = usePolar();

  if (phase === 'connected') {
    const ok = packet?.status === 'ok';
    const detail = packet ? describe(packet) : 'Connected to this phone';
    return (
      <StatusCard
        name={deviceName ?? name}
        detail={charging ? 'Take the armband off the charger and put it on' : detail}
        status={ok ? `${Math.round(packet.data.hr_bpm)} bpm` : 'No signal'}
        tone={ok ? 'good' : 'warning'}
        action={{ label: 'Disconnect', onPress: disconnect }}
      />
    );
  }
  if (phase !== 'off') return <StatusCard name={name} {...BUSY[phase]} action={{ label: 'Cancel', onPress: disconnect }} />;

  const action = { label: 'Connect to this phone', onPress: connect };
  if (error) return <StatusCard name={name} detail={error} status="Not connected" tone="bad" action={action} />;
  if (!hubStatus) return <StatusCard name={name} detail={whyUnknown} status="Unknown" tone="neutral" action={action} />;
  const { label, detail, tone } = SOURCE_STATUS[hubStatus];
  const fromElsewhere = hubStatus === 'ok' || hubStatus === 'no_signal';
  return (
    <StatusCard
      name={name}
      detail={fromElsewhere ? 'Another device is sending Polar data. Stop it before you connect here.' : detail}
      status={label}
      tone={tone}
      action={action}
    />
  );
}

/** The technical reasons come from polarState.ts; this is what the user can do about them. */
function describe({ data, reason }: PolarPacket): string {
  if (data) return data.rmssd_ms === null ? 'Connected to this phone' : `Connected to this phone, RMSSD ${data.rmssd_ms.toFixed(0)} ms`;
  if (reason.includes('skin contact') || reason.includes('armband off')) return 'Put the armband on, snug against the skin';
  if (reason.includes('poor signal') || reason.includes('disagrees')) return 'Keep your arm still for a moment';
  return 'Waiting for the heart rate. The armband must sit snug on your arm';
}
