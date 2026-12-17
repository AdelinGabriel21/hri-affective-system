import { activateKeepAwakeAsync, deactivateKeepAwake } from 'expo-keep-awake';
import { useEffect } from 'react';

import { useHub } from '@/mqtt/HubProvider';
import { isSessionRunning } from '@/mqtt/hubState';

const TAG = 'session';

/**
 * Keeps the screen on during a session, on every screen: soon after it turns off, Android pauses the app,
 * and with it the Polar stream and the MQTT connection.
 * Best effort: unlike expo's useKeepAwake, a refused wake lock does not surface as an error.
 */
export function KeepScreenOn() {
  const active = isSessionRunning(useHub().session);
  useEffect(() => {
    if (!active) return;
    const ignore = () => {};
    const activated = activateKeepAwakeAsync(TAG).catch(ignore);
    return () => {
      activated.then(() => deactivateKeepAwake(TAG)).catch(ignore);
    };
  }, [active]);
  return null;
}
