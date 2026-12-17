// Bluetooth side of the Polar Verity Sense as data: UUIDs, commands and packet formats.
// Port of sensory-inputs/polar-strap/polar_reader.py; keep both in step (golden.test.ts compares them).

export const HR_SERVICE_UUID = '0000180d-0000-1000-8000-00805f9b34fb';
export const HR_MEASUREMENT_UUID = '00002a37-0000-1000-8000-00805f9b34fb';

// Polar Measurement Data (PMD) service, from the official polar-ble-sdk (BlePMDClient.kt)
export const PMD_SERVICE_UUID = 'fb005c80-02e7-f387-1cad-8acd2d8df0c8';
export const PMD_CONTROL_UUID = 'fb005c81-02e7-f387-1cad-8acd2d8df0c8';
export const PMD_DATA_UUID = 'fb005c82-02e7-f387-1cad-8acd2d8df0c8';
const PMD_TYPE_PPI = 0x03;
const PMD_OP_START = 0x02;
const PMD_OP_STOP = 0x03;
const PMD_RESPONSE_CODE = 0xf0;
const PPI_SAMPLE_BYTES = 6;

/** Answers to the start command, from PmdControlPointResponse in polar-ble-sdk */
export const PMD_SUCCESS = 0;
export const PMD_ALREADY_STARTED = 6;
export const PMD_IN_CHARGER = 13;

export const START_PPI = Uint8Array.of(PMD_OP_START, PMD_TYPE_PPI);
export const STOP_PPI = Uint8Array.of(PMD_OP_STOP, PMD_TYPE_PPI);

export interface HrMeasurement {
  hrBpm: number;
  rrMs: number[];
  /** null if the sensor does not report contact */
  contact: boolean | null;
}

export interface Beat {
  ppiMs: number;
  /** null for RR intervals from the standard HR service */
  errorMs: number | null;
  /** The sensor itself calls the beat unreliable, e.g. because of movement */
  blocker: boolean;
  contact?: boolean | null;
}

const uint16 = (data: Uint8Array, i: number) => (data[i] ?? 0) | ((data[i + 1] ?? 0) << 8);

/** Python's round(): halves go to the even number, unlike Math.round(). */
function roundHalfEven(x: number): number {
  const floor = Math.floor(x);
  if (x - floor !== 0.5) return Math.round(x);
  return floor % 2 === 0 ? floor : floor + 1;
}

/**
 * Decode a Heart Rate Measurement notification (characteristic 0x2A37); null if it is malformed.
 *
 * Byte 0 is a flags field:
 *   bit 0    heart rate value is uint16 (otherwise uint8)
 *   bit 2    sensor contact feature supported; if set, bit 1 = contact detected
 *   bit 3    energy expended field present (uint16, skipped)
 *   bit 4    RR intervals present (uint16 each, in units of 1/1024 s)
 * All multi-byte values are little-endian.
 */
export function parseHrMeasurement(data: Uint8Array): HrMeasurement | null {
  if (data.length < 1) return null;
  const flags = data[0];
  let i = 1;
  let hrBpm: number;
  if (flags & 0x01) {
    hrBpm = uint16(data, i);
    i += 2;
  } else {
    if (data.length < 2) return null;
    hrBpm = data[i];
    i += 1;
  }
  const contact = flags & 0x04 ? (flags & 0x02) !== 0 : null;
  if (flags & 0x08) i += 2;
  const rrMs: number[] = [];
  if (flags & 0x10) {
    for (; i + 1 < data.length; i += 2) rrMs.push(roundHalfEven((uint16(data, i) * 1000) / 1024));
  }
  return { hrBpm, rrMs, contact };
}

/**
 * Decode a PMD data notification carrying PPI samples; null if it is not a PPI frame.
 *
 * Frame: byte 0 measurement type (low 6 bits), bytes 1-8 timestamp, byte 9 frame type
 * (bit 7 = compressed, PPI only uses uncompressed type 0), then samples.
 * Each 6-byte sample, little-endian:
 *   byte 0     heart rate (bpm)
 *   bytes 1-2  peak-to-peak interval (ms)
 *   bytes 3-4  error estimate of that interval (ms)
 *   byte 5     flags: bit 0 blocker, bit 1 skin contact, bit 2 skin contact supported
 */
export function parsePmdPpi(data: Uint8Array): Beat[] | null {
  if (data.length < 10 || (data[0] & 0x3f) !== PMD_TYPE_PPI || data[9] !== 0) return null;
  const beats: Beat[] = [];
  for (let i = 10; i + PPI_SAMPLE_BYTES <= data.length; i += PPI_SAMPLE_BYTES) {
    const flags = data[i + 5];
    beats.push({
      ppiMs: uint16(data, i + 1),
      errorMs: uint16(data, i + 3),
      blocker: (flags & 0x01) !== 0,
      contact: flags & 0x04 ? (flags & 0x02) !== 0 : null,
    });
  }
  return beats;
}

/** The sensor's answer to START_PPI (a PMD_... code); null for other messages. */
export function parseStartPpiResponse(data: Uint8Array): number | null {
  // [0xF0, echoed op code, measurement type, error code, ...]
  const isResponse = data.length >= 4 && data[0] === PMD_RESPONSE_CODE && data[1] === PMD_OP_START;
  return isResponse ? data[3] : null;
}
