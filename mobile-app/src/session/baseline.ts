// Same value as BASELINE_SECONDS in hub-server/fusion-engine (not part of the contract, so keep them in sync)
export const BASELINE_SECONDS = 60;

/**
 * Seconds left in the baseline, or null while the hub is still waiting for a sensor.
 * The hub's 60 s start with the first sensor sample, not with the start command.
 */
export function baselineSecondsLeft(startedAtMs: number | null, nowMs: number): number | null {
  if (startedAtMs === null) return null;
  const left = BASELINE_SECONDS - Math.floor((nowMs - startedAtMs) / 1000);
  return Math.min(BASELINE_SECONDS, Math.max(0, left));
}
