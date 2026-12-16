// What to publish for the Polar, given its notifications: artifact rejection, RMSSD, heart rate
// cross-checks and the reasons for "no_signal". No Bluetooth and no React in here.
// Port of sensory-inputs/polar-strap/polar_reader.py; keep both in step (golden.test.ts compares them).
// All times are seconds, as in the Python reader.

import { parseHrMeasurement, parsePmdPpi, type Beat } from './protocol.ts';

/** No HR notification for this long -> no_signal (in PPI mode it comes every ~5 s, sometimes 7+ s) */
const NO_DATA_SECONDS = 12;
/** Beat intervals kept for RMSSD */
const RMSSD_WINDOW_SECONDS = 60;
/** PPI was streaming but stopped -> treat as not worn */
const PPI_TIMEOUT_SECONDS = 10;

// Artifact rejection for RMSSD
/** Sensor's own error estimate above this -> beat rejected (median 5-9 ms worn, 38-51 ms off the arm) */
const MAX_PPI_ERROR_MS = 30;
const MIN_RR_MS = 300;
const MAX_RR_MS = 2000;
/** Interval jumping more than this vs the previous one -> artifact */
const MAX_SUCCESSIVE_CHANGE = 0.2;
/** Interval further than this from the window median -> artifact (catches runs of missed beats) */
const MAX_DEVIATION_FROM_MEDIAN = 0.35;
/** Fewer successive differences than this -> RMSSD is null */
const MIN_RMSSD_DIFFS = 20;

// Heart rate: while PPI streams, HR comes from clean beats, because the HR service is coarse in PPI
// mode and drifts when the armband is off. Both are compared, since off the arm the sensor can keep
// producing plausible beats with contact = true.
/** Beats used for the published HR (about two 5 s batches) */
const HR_RECENT_SECONDS = 10;
const MAX_HR_DISAGREEMENT_BPM = 15;
const MAX_PPI_VS_SENSOR_BPM = 20;
/** Fewer clean beats than this in the last HR_RECENT_SECONDS -> poor signal */
const MIN_RECENT_CLEAN_FRACTION = 0.5;

export interface PolarData {
  hr_bpm: number;
  rr_ms: number[] | null;
  rmssd_ms: number | null;
  contact: boolean | null;
}

export type HrSource = 'ppi' | 'sensor';

export type PolarPacket =
  | { status: 'ok'; data: PolarData; reason: null; hrSource: HrSource }
  | { status: 'no_signal'; data: null; reason: string; hrSource: null };

const round1 = (x: number) => Math.round(x * 10) / 10;

export function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  const middle = sorted.length >> 1;
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

/** Checks that need only the beat itself: sensor flags and physiological range. */
export function isReliable(beat: Beat): boolean {
  return (
    !beat.blocker &&
    beat.contact !== false &&
    (beat.errorMs === null || beat.errorMs <= MAX_PPI_ERROR_MS) &&
    beat.ppiMs >= MIN_RR_MS &&
    beat.ppiMs <= MAX_RR_MS
  );
}

/**
 * Artifact rejection; returns the indices of the kept beats and the successive differences in ms.
 *
 * A difference is only taken between two beats that were next to each other and both kept.
 * Bridging a rejected beat would compare non-adjacent intervals and inflate RMSSD.
 */
export function cleanBeats(beats: Beat[]): { kept: number[]; diffs: number[] } {
  const kept: number[] = [];
  const diffs: number[] = [];
  const reliable = beats.filter(isReliable).map((beat) => beat.ppiMs);
  if (reliable.length === 0) return { kept, diffs };
  const middle = median(reliable);
  let previous: number | null = null; // last kept interval, reset by every rejected beat
  beats.forEach((beat, i) => {
    const rr = beat.ppiMs;
    const outlier = Math.abs(rr - middle) > MAX_DEVIATION_FROM_MEDIAN * middle;
    const jump = previous !== null && Math.abs(rr - previous) > MAX_SUCCESSIVE_CHANGE * previous;
    if (!isReliable(beat) || outlier || jump) {
      previous = null;
      return;
    }
    if (previous !== null) diffs.push(rr - previous);
    previous = rr;
    kept.push(i);
  });
  return { kept, diffs };
}

/** RMSSD in ms (root mean square of successive differences), or null without enough clean data. */
export function computeRmssd(beats: Beat[]): number | null {
  const { diffs } = cleanBeats(beats);
  if (diffs.length < MIN_RMSSD_DIFFS) return null;
  return round1(Math.sqrt(diffs.reduce((sum, d) => sum + d * d, 0) / diffs.length));
}

/** Latest values from the sensor; the Bluetooth callbacks feed it, the 1 Hz publisher reads it. */
export class PolarState {
  private connected = false;
  private hr: number | null = null;
  private hrContact: boolean | null = null;
  private lastNotification = 0;
  private pendingRr: number[] = []; // intervals since the last publish
  private beats: { at: number; beat: Beat }[] = [];
  private rrSupported = false; // true once intervals arrive from either source
  private ppiActive = false; // true once the first PPI sample arrives
  private ppiContact: boolean | null = null;
  private lastPpi = 0;

  onConnected(): void {
    this.connected = true;
    this.ppiActive = false;
    this.ppiContact = null;
    this.lastPpi = 0;
    this.beats = []; // beats from before a reconnect are not adjacent to new ones
  }

  onDisconnected(): void {
    this.connected = false;
  }

  onHrNotification(bytes: Uint8Array, now: number): void {
    const parsed = parseHrMeasurement(bytes);
    if (!parsed) return;
    this.hr = parsed.hrBpm;
    this.hrContact = parsed.contact;
    this.lastNotification = now;
    if (parsed.rrMs.length > 0) {
      this.addBeats(parsed.rrMs.map((ppiMs) => ({ ppiMs, errorMs: null, blocker: false })), now);
    }
  }

  onPmdData(bytes: Uint8Array, now: number): void {
    const beats = parsePmdPpi(bytes);
    if (!beats || beats.length === 0) return;
    this.ppiActive = true;
    this.lastPpi = now;
    this.ppiContact = beats[beats.length - 1].contact ?? null;
    this.addBeats(beats, now);
  }

  /** The next message for telemetry/polar; also empties the list of intervals since the last one. */
  takePacket(now: number): PolarPacket {
    const rr = this.pendingRr;
    this.pendingRr = [];
    const result = this.heartRate(now);
    if ('reason' in result) return { status: 'no_signal', data: null, reason: result.reason, hrSource: null };
    return {
      status: 'ok',
      data: {
        hr_bpm: round1(result.hr),
        rr_ms: this.rrSupported ? rr : null,
        rmssd_ms: computeRmssd(this.beats.map(({ beat }) => beat)),
        contact: this.contact,
      },
      reason: null,
      hrSource: result.source,
    };
  }

  private get contact(): boolean | null {
    return this.ppiActive ? this.ppiContact : this.hrContact;
  }

  private addBeats(beats: Beat[], now: number): void {
    this.rrSupported = true;
    const last = this.beats.at(-1);
    if (last && now - last.at > PPI_TIMEOUT_SECONDS) this.beats = []; // gap (armband off): don't diff across it
    for (const beat of beats) {
      if (!beat.blocker) this.pendingRr.push(beat.ppiMs);
      this.beats.push({ at: now, beat });
    }
    this.beats = this.beats.filter(({ at }) => now - at <= RMSSD_WINDOW_SECONDS);
  }

  /**
   * PPI beats from the last `seconds`, and the intervals among them that survived cleaning.
   * Cleaning runs over the whole window, so the median and jump rules have context for new beats too.
   */
  private recentBeats(now: number, seconds: number): { total: number; intervals: number[] } {
    const kept = new Set(cleanBeats(this.beats.map(({ beat }) => beat)).kept);
    let total = 0;
    const intervals: number[] = [];
    this.beats.forEach(({ at, beat }, i) => {
      if (now - at > seconds || beat.errorMs === null) return;
      total += 1;
      if (kept.has(i)) intervals.push(beat.ppiMs);
    });
    return { total, intervals };
  }

  private heartRate(now: number): { hr: number; source: HrSource } | { reason: string } {
    const hr = this.hr;
    const hrMissing = now - this.lastNotification > NO_DATA_SECONDS || !hr;
    if (!this.connected) return { reason: 'not connected' };
    if (this.contact === false) return { reason: 'no skin contact' };
    if (this.ppiActive) {
      // Off the skin the armband keeps sending HR; PPI is what stops or flags no contact
      if (now - this.lastPpi > PPI_TIMEOUT_SECONDS) return { reason: 'PPI stopped (armband off?)' };
      // Taken off the arm, the sensor's own HR stopped while PPI kept sending fake beats
      if (hrMissing) return { reason: 'no heart rate data from the sensor' };
      const { total, intervals } = this.recentBeats(now, HR_RECENT_SECONDS);
      if (total > 0 && intervals.length / total < MIN_RECENT_CLEAN_FRACTION) {
        return { reason: `poor signal (${intervals.length}/${total} recent beats clean)` };
      }
      if (intervals.length > 0) {
        const ppiHr = 60000 / median(intervals);
        if (Math.abs(ppiHr - hr) > MAX_PPI_VS_SENSOR_BPM) {
          return { reason: `PPI HR ${ppiHr.toFixed(0)} disagrees with sensor HR ${hr}` };
        }
        return { hr: ppiHr, source: 'ppi' };
      }
    }
    // Fallback: the HR service (before PPI starts, or when no recent beat was clean)
    if (hrMissing) return { reason: 'no heart rate data' };
    if (this.ppiActive) {
      const { intervals } = this.recentBeats(now, RMSSD_WINDOW_SECONDS);
      if (intervals.length > 0) {
        const reference = 60000 / median(intervals);
        if (Math.abs(hr - reference) > MAX_HR_DISAGREEMENT_BPM) {
          return { reason: `HR ${hr} disagrees with clean PPI beats (${reference.toFixed(0)} bpm)` };
        }
      }
    }
    return { hr, source: 'sensor' };
  }
}
