import type { PolarDevice, PolarListener } from './connectionTypes';

/** The browser version is only for looking at screens; react-native-ble-plx has no web support. */
export class PolarConnection {
  constructor(_listener: PolarListener) {}

  start(_known: PolarDevice | null): Promise<void> {
    return Promise.reject(new Error('The armband can only be connected in the Android app.'));
  }

  async stop(): Promise<void> {}
}
