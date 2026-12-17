import { createContext, use, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';

import { useHub } from '@/mqtt/HubProvider';
import { PolarConnection } from './connection';
import type { ConnectionPhase } from './connectionTypes';
import { loadLastDevice, saveLastDevice } from './lastDevice';
import { PolarState, type PolarPacket } from './polarState';

const PUBLISH_MS = 1000;

interface Polar {
  phase: ConnectionPhase;
  deviceName: string | null;
  /** The last packet that was published; null while the armband is not used by this phone */
  packet: PolarPacket | null;
  charging: boolean;
  error: string | null;
  connect: () => void;
  disconnect: () => void;
}

const PolarContext = createContext<Polar | null>(null);

export function usePolar(): Polar {
  const polar = use(PolarContext);
  if (!polar) throw new Error('usePolar must be used inside <PolarProvider>');
  return polar;
}

/** Keeps the armband connected and publishes telemetry/polar once per second, whatever screen is open. */
export function PolarProvider({ children }: { children: ReactNode }) {
  const { publishPolar } = useHub();
  const [phase, setPhase] = useState<ConnectionPhase>('off');
  const [deviceName, setDeviceName] = useState<string | null>(null);
  const [packet, setPacket] = useState<PolarPacket | null>(null);
  const [charging, setCharging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const connection = useRef<PolarConnection | null>(null);
  const [state, setState] = useState<PolarState | null>(null); // set from connect() until disconnect()

  const connect = useCallback(() => {
    if (connection.current) return;
    const polar = new PolarState();
    const seconds = () => Date.now() / 1000;
    const current = new PolarConnection({
      onPhase: (next, device) => {
        setPhase(next);
        if (device) setDeviceName(device.name);
        if (next === 'connected' && device) saveLastDevice(device);
      },
      onConnected: () => polar.onConnected(),
      onDisconnected: () => {
        polar.onDisconnected();
        setCharging(false);
      },
      onCharging: setCharging,
      onHr: (bytes) => polar.onHrNotification(bytes, seconds()),
      onPpi: (bytes) => polar.onPmdData(bytes, seconds()),
    });
    connection.current = current;
    setError(null);
    setState(polar);
    current
      .start(loadLastDevice())
      .catch((e: unknown) => setError(e instanceof Error ? e.message : 'Could not connect to the armband.'))
      .finally(() => {
        connection.current = null;
        setState(null);
        setPacket(null);
      });
  }, []);

  const disconnect = useCallback(() => void connection.current?.stop(), []);

  // Also while connecting and reconnecting: then it publishes "no_signal", so the hub knows why data is missing
  useEffect(() => {
    if (!state) return;
    const timer = setInterval(() => {
      const next = state.takePacket(Date.now() / 1000);
      publishPolar(next.data);
      setPacket(next);
    }, PUBLISH_MS);
    return () => clearInterval(timer);
  }, [state, publishPolar]);

  useEffect(() => () => void connection.current?.stop(), []);

  const polar = useMemo(
    () => ({ phase, deviceName, packet, charging, error, connect, disconnect }),
    [phase, deviceName, packet, charging, error, connect, disconnect],
  );
  return <PolarContext value={polar}>{children}</PolarContext>;
}
