import { File, Paths } from 'expo-file-system';

import type { PolarDevice } from './connectionTypes';

// A small file is enough for one value; expo-file-system is already part of every Expo build.
const file = () => new File(Paths.document, 'polar-device.json');

export function loadLastDevice(): PolarDevice | null {
  try {
    const saved: unknown = JSON.parse(file().textSync());
    const { id, name } = saved as PolarDevice;
    return typeof id === 'string' && typeof name === 'string' ? { id, name } : null;
  } catch {
    return null; // nothing saved yet, or unreadable: scan instead
  }
}

export function saveLastDevice({ id, name }: PolarDevice): void {
  try {
    file().write(JSON.stringify({ id, name }));
  } catch (error) {
    console.warn('[POLAR] Could not remember the armband:', error);
  }
}
