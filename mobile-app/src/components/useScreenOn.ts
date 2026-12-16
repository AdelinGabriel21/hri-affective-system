import { activateKeepAwakeAsync, deactivateKeepAwake } from 'expo-keep-awake';
import { useEffect } from 'react';

const TAG = 'session';

/**
 * Keep the screen on while mounted: Android cuts the MQTT connection soon after it turns off.
 * Best effort: unlike expo's useKeepAwake, a refused wake lock does not surface as an error.
 */
export function useScreenOn() {
  useEffect(() => {
    const ignore = () => {};
    const activated = activateKeepAwakeAsync(TAG).catch(ignore);
    return () => {
      activated.then(() => deactivateKeepAwake(TAG)).catch(ignore);
    };
  }, []);
}
