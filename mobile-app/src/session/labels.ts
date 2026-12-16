import type { RobotState, SensorName, SessionPhase, SourceStatus } from '@/mqtt/contract';
import type { Tone } from '@/theme';

/** The question bank (story B6) will define the real list; the hub only stores the id for now. */
export const INTERVIEW_TYPES = [
  { id: 'software_junior', name: 'Junior software developer', description: 'Projects, teamwork and basic technical questions' },
  { id: 'general_hr', name: 'General HR interview', description: 'Motivation, strengths and typical HR questions' },
] as const;

export function interviewTypeName(id: string | null): string {
  return INTERVIEW_TYPES.find((t) => t.id === id)?.name ?? id ?? 'Interview';
}

export const SENSORS: { id: SensorName; name: string; noSignal: string }[] = [
  { id: 'polar', name: 'Polar armband', noSignal: 'Connected, but not worn or too much movement' },
  { id: 'eeg', name: 'EEG headset', noSignal: 'Connected, but the electrodes have poor contact' },
  { id: 'cv', name: 'Camera', noSignal: 'Running, but no face in view' },
];

export const SOURCE_STATUS: Record<SourceStatus, { label: string; detail: string; tone: Tone }> = {
  ok: { label: 'OK', detail: 'Sending data', tone: 'good' },
  no_signal: { label: 'No signal', detail: 'Connected, but no valid reading', tone: 'warning' },
  calibrating: { label: 'Calibrating', detail: 'Getting ready', tone: 'warning' },
  error: { label: 'Error', detail: 'The sensor reported a problem', tone: 'bad' },
  stale: { label: 'Stopped', detail: 'It was sending, but the data stopped', tone: 'bad' },
  missing: { label: 'Not started', detail: 'No data received yet', tone: 'neutral' },
};

export const ROBOT_STATE: Record<RobotState, { label: string; detail: string; tone: Tone }> = {
  idle: { label: 'Ready', detail: 'Waiting for the next step', tone: 'good' },
  speaking: { label: 'Speaking', detail: 'The robot is talking', tone: 'good' },
  moving: { label: 'Moving', detail: 'The robot is making a gesture', tone: 'good' },
  offline: { label: 'Offline', detail: 'The robot is not connected', tone: 'bad' },
};

export const PHASE: Record<SessionPhase, { title: string; detail: string }> = {
  idle: { title: 'No session running', detail: 'You can start one now.' },
  baseline: { title: 'Measuring the baseline', detail: 'A session has started and is recording resting values.' },
  interview: { title: 'Interview in progress', detail: 'Only one session can run at a time.' },
  finished: { title: 'Last session finished', detail: 'You can start a new one now.' },
};
