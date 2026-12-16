import { useEffect, useState } from 'react';

/** Current time in ms, refreshed every `intervalMs`: for countdowns and "has the data stopped?" checks. */
export function useNow(intervalMs = 500): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(timer);
  }, [intervalMs]);
  return now;
}
