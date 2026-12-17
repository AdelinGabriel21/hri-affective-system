// MQTT contract v1 for the topics the app uses. Source of truth: docs/protocol_spec.md

export const CONTRACT_VERSION = 1;

export const TOPICS = {
  affectState: 'affect/state',
  robotStatus: 'robot/status',
  sessionState: 'session/state',
  sessionControl: 'session/control',
  polarTelemetry: 'telemetry/polar',
} as const;

export interface Envelope<T> {
  v: typeof CONTRACT_VERSION;
  source: string;
  device: string;
  /** Unix seconds, from the sender's clock */
  timestamp: number;
  status: 'ok' | 'no_signal' | 'calibrating' | 'error';
  mock: boolean;
  /** null whenever status is not "ok" */
  data: T | null;
}

export type SensorName = 'polar' | 'eeg' | 'cv';
export type SourceStatus = 'ok' | 'stale' | 'no_signal' | 'calibrating' | 'error' | 'missing';
export type AffectLabel = 'calm' | 'neutral' | 'stressed' | 'unknown';

export interface AffectState {
  session_id: string | null;
  valence: number | null;
  arousal: number | null;
  stress: number | null;
  label: AffectLabel;
  sources: Record<SensorName, SourceStatus>;
}

export type RobotState = 'offline' | 'idle' | 'speaking' | 'moving';

export interface RobotStatus {
  state: RobotState;
  last_command_id: string | null;
  robot: string | null;
}

export type SessionPhase = 'idle' | 'baseline' | 'interview' | 'finished';

export interface SessionState {
  session_id: string | null;
  phase: SessionPhase;
  interview_type: string | null;
  adaptive: boolean | null;
  /** 0-based */
  question_index: number | null;
  question_count: number | null;
  /** null outside the interview and while the robot says the intro or the closing line */
  question_text: string | null;
}

export type SessionCommand =
  | { command: 'start'; interview_type: string; adaptive: boolean }
  | { command: 'stop' }
  | { command: 'next_question' };

/** telemetry/polar, sent by the app when the armband is connected to the phone */
export interface PolarData {
  hr_bpm: number;
  /** Beat intervals since the last message; null if the sensor does not provide them */
  rr_ms: number[] | null;
  /** RMSSD over the last 60 s; null until there are enough clean beats */
  rmssd_ms: number | null;
  contact: boolean | null;
}

export type HubMessage =
  | { topic: typeof TOPICS.affectState; envelope: Envelope<AffectState> }
  | { topic: typeof TOPICS.robotStatus; envelope: Envelope<RobotStatus> }
  | { topic: typeof TOPICS.sessionState; envelope: Envelope<SessionState> };

/** What the app sends on session/control. */
export function buildSessionControl(data: SessionCommand, nowMs = Date.now()): Envelope<SessionCommand> {
  return {
    v: CONTRACT_VERSION,
    source: 'app',
    device: 'expo_app',
    timestamp: nowMs / 1000,
    status: 'ok',
    mock: false,
    data,
  };
}

/** What the app sends on telemetry/polar, once per second. Without valid data, status and data say so (rule 4). */
export function buildPolarTelemetry(data: PolarData | null, nowMs = Date.now()): Envelope<PolarData> {
  return {
    v: CONTRACT_VERSION,
    source: 'polar',
    device: 'polar_verity_sense_android',
    timestamp: nowMs / 1000,
    status: data ? 'ok' : 'no_signal',
    mock: false,
    data,
  };
}

type Json = Record<string, unknown>;

const isObject = (x: unknown): x is Json => typeof x === 'object' && x !== null && !Array.isArray(x);
const num = (x: unknown) => (typeof x === 'number' && Number.isFinite(x) ? x : null);
const str = (x: unknown) => (typeof x === 'string' ? x : null);
const oneOf = <T extends string>(x: unknown, allowed: readonly T[], fallback: T): T =>
  allowed.includes(x as T) ? (x as T) : fallback;

const SOURCE_STATUSES = ['ok', 'stale', 'no_signal', 'calibrating', 'error', 'missing'] as const;

function parseAffect(d: Json): AffectState {
  const sources = isObject(d.sources) ? d.sources : {};
  return {
    session_id: str(d.session_id),
    valence: num(d.valence),
    arousal: num(d.arousal),
    stress: num(d.stress),
    label: oneOf(d.label, ['calm', 'neutral', 'stressed', 'unknown'], 'unknown'),
    sources: {
      polar: oneOf(sources.polar, SOURCE_STATUSES, 'missing'),
      eeg: oneOf(sources.eeg, SOURCE_STATUSES, 'missing'),
      cv: oneOf(sources.cv, SOURCE_STATUSES, 'missing'),
    },
  };
}

function parseRobot(d: Json): RobotStatus {
  return {
    state: oneOf(d.state, ['offline', 'idle', 'speaking', 'moving'], 'offline'),
    last_command_id: str(d.last_command_id),
    robot: str(d.robot),
  };
}

function parseSession(d: Json): SessionState {
  return {
    session_id: str(d.session_id),
    phase: oneOf(d.phase, ['idle', 'baseline', 'interview', 'finished'], 'idle'),
    interview_type: str(d.interview_type),
    adaptive: typeof d.adaptive === 'boolean' ? d.adaptive : null,
    question_index: num(d.question_index),
    question_count: num(d.question_count),
    question_text: str(d.question_text),
  };
}

/**
 * Parse one broker message; null if it is not a v1 envelope on a topic the app knows.
 * Unknown extra fields are ignored, so additive contract changes do not break the app.
 */
export function parseHubMessage(topic: string, payload: string): HubMessage | null {
  let raw: unknown;
  try {
    raw = JSON.parse(payload);
  } catch {
    return null;
  }
  if (!isObject(raw) || raw.v !== CONTRACT_VERSION) return null;
  const message = raw;

  const status = oneOf(message.status, ['ok', 'no_signal', 'calibrating', 'error'], 'error');
  const data = status === 'ok' && isObject(message.data) ? message.data : null;
  const wrap = <T>(parse: (d: Json) => T): Envelope<T> => ({
    v: CONTRACT_VERSION,
    source: str(message.source) ?? '',
    device: str(message.device) ?? '',
    timestamp: num(message.timestamp) ?? 0,
    status,
    mock: message.mock === true,
    data: data && parse(data),
  });

  switch (topic) {
    case TOPICS.affectState:
      return { topic, envelope: wrap(parseAffect) };
    case TOPICS.robotStatus:
      return { topic, envelope: wrap(parseRobot) };
    case TOPICS.sessionState:
      return { topic, envelope: wrap(parseSession) };
    default:
      return null;
  }
}
