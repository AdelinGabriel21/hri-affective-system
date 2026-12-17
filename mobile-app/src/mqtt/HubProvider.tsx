import mqtt, { type MqttClient } from 'mqtt';
import { createContext, use, useCallback, useEffect, useMemo, useReducer, useRef, type ReactNode } from 'react';

import { MQTT_PASSWORD, MQTT_URL, MQTT_USERNAME } from '@/config';
import {
  buildPolarTelemetry,
  buildSessionControl,
  parseHubMessage,
  TOPICS,
  type PolarData,
  type SessionCommand,
} from './contract';
import { hubReducer, initialHubState, type HubState } from './hubState';

/** Without a connection for this long, the badge changes from "reconnecting" to "offline" (it keeps trying). */
const OFFLINE_AFTER_MS = 15_000;
const ACK_TIMEOUT_MS = 5_000;

interface Hub extends HubState {
  /** Publish on session/control; resolves when the broker has the message, not when the hub acted on it. */
  send: (command: SessionCommand) => Promise<void>;
  /** Publish telemetry/polar; null data means "no_signal". Dropped while offline: late telemetry is worthless. */
  publishPolar: (data: PolarData | null) => void;
}

const HubContext = createContext<Hub | null>(null);

export function useHub(): Hub {
  const hub = use(HubContext);
  if (!hub) throw new Error('useHub must be used inside <HubProvider>');
  return hub;
}

/** One MQTT client for the whole app. */
export function HubProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(hubReducer, initialHubState);
  const clientRef = useRef<MqttClient | null>(null);

  useEffect(() => {
    const client = mqtt.connect(MQTT_URL, {
      clientId: `hri-app-${Math.random().toString(16).slice(2, 10)}`,
      username: MQTT_USERNAME,
      password: MQTT_PASSWORD,
      keepalive: 20,
      reconnectPeriod: 3_000,
      connectTimeout: 10_000,
      resubscribe: false, // done on every 'connect' below
      timerVariant: 'native', // React Native has no Web Workers, which mqtt.js otherwise tries for its timers
    });
    clientRef.current = client;

    let offlineTimer: ReturnType<typeof setTimeout> | undefined;
    const startOfflineTimer = () => {
      offlineTimer ??= setTimeout(() => dispatch({ type: 'connection', status: 'offline' }), OFFLINE_AFTER_MS);
    };
    startOfflineTimer();

    client.on('connect', () => {
      clearTimeout(offlineTimer);
      offlineTimer = undefined;
      dispatch({ type: 'connection', status: 'connected' });
      // session/state and robot/status are retained, so both arrive right after this
      client.subscribe({
        [TOPICS.sessionState]: { qos: 1 },
        [TOPICS.robotStatus]: { qos: 1 },
        [TOPICS.affectState]: { qos: 0 },
      });
    });
    client.on('close', () => {
      // 'close' also fires after every failed retry: only the first one starts the timer
      if (offlineTimer === undefined) dispatch({ type: 'connection', status: 'reconnecting' });
      startOfflineTimer();
    });
    client.on('error', (error) => console.warn('[MQTT]', error.message));
    client.on('message', (topic, payload, packet) => {
      const message = parseHubMessage(topic, payload.toString());
      if (message) dispatch({ type: 'message', message, retained: packet.retain, receivedAt: Date.now() });
    });

    return () => {
      clearTimeout(offlineTimer);
      clientRef.current = null;
      client.removeAllListeners('close');
      client.end(true);
    };
  }, []);

  const send = useCallback((command: SessionCommand) => {
    return new Promise<void>((resolve, reject) => {
      const client = clientRef.current;
      // mqtt.js would queue the message and deliver it whenever the phone is back online: a "start" must not do that
      if (!client?.connected) {
        reject(new Error('No connection to the server.'));
        return;
      }
      const timer = setTimeout(() => reject(new Error('The server did not confirm the message.')), ACK_TIMEOUT_MS);
      client.publish(TOPICS.sessionControl, JSON.stringify(buildSessionControl(command)), { qos: 1 }, (error) => {
        clearTimeout(timer);
        if (error) reject(error);
        else resolve();
      });
    });
  }, []);

  const publishPolar = useCallback((data: PolarData | null) => {
    const client = clientRef.current;
    if (client?.connected) client.publish(TOPICS.polarTelemetry, JSON.stringify(buildPolarTelemetry(data)), { qos: 0 });
  }, []);

  const hub = useMemo(() => ({ ...state, send, publishPolar }), [state, send, publishPolar]);
  return <HubContext value={hub}>{children}</HubContext>;
}
