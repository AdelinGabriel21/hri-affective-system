import { TOPICS, type AffectState, type HubMessage, type RobotStatus, type SessionState } from './contract.ts';

export type ConnectionStatus = 'connecting' | 'connected' | 'reconnecting' | 'offline';

export interface HubState {
  connection: ConnectionStatus;
  affect: AffectState | null;
  /** Phone time (ms) of the last affect/state; the hub sends one per second while it runs */
  affectAt: number | null;
  robot: RobotStatus | null;
  session: SessionState | null;
  /** Phone time (ms) at which the hub started the baseline clock, null until a sensor sends data */
  baselineStartedAt: number | null;
  /** Phone time (ms) the session began, if the app joined a baseline that was already running */
  joinedBaselineFrom: number | null;
}

export const initialHubState: HubState = {
  connection: 'connecting',
  affect: null,
  affectAt: null,
  robot: null,
  session: null,
  baselineStartedAt: null,
  joinedBaselineFrom: null,
};

export type HubAction =
  | { type: 'connection'; status: ConnectionStatus }
  | { type: 'message'; message: HubMessage; retained: boolean; receivedAt: number };

export function hubReducer(state: HubState, action: HubAction): HubState {
  if (action.type === 'connection') {
    return state.connection === action.status ? state : { ...state, connection: action.status };
  }

  const { message, retained, receivedAt } = action;
  switch (message.topic) {
    case TOPICS.robotStatus:
      return { ...state, robot: message.envelope.data };

    case TOPICS.sessionState: {
      const session = message.envelope.data;
      const sameBaseline =
        session?.phase === 'baseline' &&
        state.session?.phase === 'baseline' &&
        state.session.session_id === session.session_id;
      if (sameBaseline) return { ...state, session }; // e.g. the retained copy after a reconnect
      return {
        ...state,
        session,
        baselineStartedAt: null,
        // Retained = the session began before we connected, so count from its own timestamp
        joinedBaselineFrom:
          retained && session?.phase === 'baseline' ? Math.min(receivedAt, message.envelope.timestamp * 1000) : null,
      };
    }

    case TOPICS.affectState: {
      const affect = message.envelope.data;
      const sensorActive = affect !== null && Object.values(affect.sources).includes('ok');
      const baselineStartedAt =
        state.session?.phase === 'baseline' && state.baselineStartedAt === null && sensorActive
          ? (state.joinedBaselineFrom ?? receivedAt)
          : state.baselineStartedAt;
      return { ...state, affect, affectAt: receivedAt, baselineStartedAt };
    }
  }
}

/** The hub publishes affect/state every second, so silence means the fusion engine is down. */
export const HUB_SILENT_MS = 5000;

export function isHubAlive(state: HubState, now: number): boolean {
  return state.connection === 'connected' && state.affectAt !== null && now - state.affectAt < HUB_SILENT_MS;
}

export function isSessionRunning(session: SessionState | null): boolean {
  return session?.phase === 'baseline' || session?.phase === 'interview';
}
