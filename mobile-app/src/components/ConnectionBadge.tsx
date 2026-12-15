import { useHub } from '@/mqtt/HubProvider';
import type { ConnectionStatus } from '@/mqtt/hubState';
import type { Tone } from '@/theme';
import { Pill } from './Pill';

const BADGE: Record<ConnectionStatus, { label: string; tone: Tone }> = {
  connecting: { label: 'Connecting', tone: 'warning' },
  connected: { label: 'Connected', tone: 'good' },
  reconnecting: { label: 'Reconnecting', tone: 'warning' },
  offline: { label: 'Offline', tone: 'bad' },
};

export function ConnectionBadge() {
  return <Pill {...BADGE[useHub().connection]} />;
}
