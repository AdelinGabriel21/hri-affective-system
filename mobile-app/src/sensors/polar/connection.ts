// Bluetooth connection to the Polar Verity Sense: find it, keep it connected, hand over the raw bytes.
// What the bytes mean is decided in protocol.ts and polarState.ts.

import { PermissionsAndroid, Platform } from 'react-native';
import { BleManager, ScanMode, State, type Subscription } from 'react-native-ble-plx';

import type { ConnectionPhase, PolarDevice, PolarListener } from './connectionTypes';
import {
  HR_MEASUREMENT_UUID,
  HR_SERVICE_UUID,
  parseStartPpiResponse,
  PMD_ALREADY_STARTED,
  PMD_CONTROL_UUID,
  PMD_DATA_UUID,
  PMD_IN_CHARGER,
  PMD_SERVICE_UUID,
  PMD_SUCCESS,
  START_PPI,
  STOP_PPI,
} from './protocol';

const SCAN_MS = 15_000;
/** Kept short so that a failed attempt plus the next one still fit into 10 s */
const CONNECT_TIMEOUT_MS = 6_000;
const RETRY_DELAY_MS = 1_000;
/** Android often fails the very first connection attempts for no reason */
const FIRST_CONNECT_ATTEMPTS = 3;
/** PPI batches are longer than the default 20 bytes per notification */
const MTU = 247;
const STOP_PPI_TIMEOUT_MS = 2_000;
/** The sensor refused PPI, usually because it is on the charger: ask again after this */
const PPI_RETRY_MS = 5_000;

let manager: BleManager | undefined; // created on first use: it starts Android's Bluetooth stack
const ble = () => (manager ??= new BleManager());

const toBytes = (base64: string) => Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
const toBase64 = (bytes: Uint8Array) => btoa(String.fromCharCode(...bytes));
const ignore = () => {};

async function requestPermissions(): Promise<void> {
  const needed =
    Number(Platform.Version) >= 31
      ? [PermissionsAndroid.PERMISSIONS.BLUETOOTH_SCAN, PermissionsAndroid.PERMISSIONS.BLUETOOTH_CONNECT]
      : [PermissionsAndroid.PERMISSIONS.ACCESS_FINE_LOCATION];
  const result = await PermissionsAndroid.requestMultiple(needed);
  if (!needed.every((p) => result[p] === PermissionsAndroid.RESULTS.GRANTED)) {
    throw new Error('The app may not use Bluetooth. Allow "Nearby devices" in the Android settings of this app.');
  }
}

/** One connect() of the user, until disconnect(). `stopped` resolves when the user wants it to end. */
class Run {
  isStopped = false;
  stop!: () => void;
  readonly stopped = new Promise<void>((resolve) => {
    this.stop = () => {
      this.isStopped = true;
      resolve();
    };
  });

  pause(ms: number): Promise<void> {
    return Promise.race([this.stopped, new Promise<void>((resolve) => setTimeout(resolve, ms))]);
  }
}

export class PolarConnection {
  private run: Run | null = null;
  private loop: Promise<void> = Promise.resolve();
  private deviceId: string | null = null;

  constructor(private readonly listener: PolarListener) {}

  /**
   * Connect and stay connected until stop(). `known` is the armband used last time: it is contacted directly,
   * without scanning. Resolves after stop(); rejects if the first connection can't be made.
   */
  start(known: PolarDevice | null): Promise<void> {
    const run = new Run();
    this.run = run;
    this.loop = this.keepConnected(run, known).finally(() => {
      this.phase('off', null);
    });
    return this.loop;
  }

  async stop(): Promise<void> {
    this.run?.stop();
    if (this.deviceId && !(await ble().isDeviceConnected(this.deviceId).catch(() => false))) {
      await ble().cancelDeviceConnection(this.deviceId).catch(ignore); // aborts an attempt in progress
    }
    await this.loop.catch(ignore);
  }

  private phase(phase: ConnectionPhase, device: PolarDevice | null): void {
    this.listener.onPhase(phase, device);
  }

  private async keepConnected(run: Run, known: PolarDevice | null): Promise<void> {
    await requestPermissions();
    let device = known;
    let wasConnected = false;
    let failures = 0;

    while (!run.isStopped) {
      await this.waitForBluetooth(run);
      if (run.isStopped) return;
      if (!device) {
        this.phase('searching', null);
        device = await this.scan(run);
        if (!device) return;
      }
      this.phase(wasConnected ? 'reconnecting' : 'connecting', device);
      try {
        await this.connectOnce(run, device, () => (wasConnected = true));
      } catch (error) {
        console.warn('[POLAR] Connection failed:', error instanceof Error ? error.message : error);
        if (!wasConnected && device === known) {
          device = null; // perhaps it's another armband today: look for any Polar
        } else if (!wasConnected && ++failures >= FIRST_CONNECT_ATTEMPTS) {
          throw new Error('The armband does not answer. Switch it off and on, and close Polar Flow.');
        }
      }
      if (run.isStopped) return;
      // After a drop only the same armband is tried again, so it can't end up on someone else's
      if (wasConnected) this.phase('reconnecting', device);
      await run.pause(RETRY_DELAY_MS);
    }
  }

  private waitForBluetooth(run: Run): Promise<void> {
    let subscription: Subscription | undefined;
    const poweredOn = new Promise<void>((resolve) => {
      subscription = ble().onStateChange((state) => {
        if (state === State.PoweredOn) resolve();
        else if (state === State.PoweredOff) this.phase('bluetooth_off', null);
      }, true);
    });
    return Promise.race([poweredOn, run.stopped]).finally(() => subscription?.remove());
  }

  /** The first Polar that shows up; null if stopped meanwhile. */
  private async scan(run: Run): Promise<PolarDevice | null> {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const found = new Promise<PolarDevice>((resolve, reject) => {
      timer = setTimeout(
        () => reject(new Error('No Polar armband found. Is it on, worn, and not connected to another phone or laptop?')),
        SCAN_MS,
      );
      ble().startDeviceScan(null, { scanMode: ScanMode.LowLatency }, (error, device) => {
        const name = device?.name ?? device?.localName;
        if (error) reject(error);
        else if (device && name?.startsWith('Polar')) resolve({ id: device.id, name });
      });
    });
    try {
      return await Promise.race([found, run.stopped.then(() => null)]);
    } finally {
      clearTimeout(timer);
      ble().stopDeviceScan();
    }
  }

  /** Connect, subscribe and wait until the link is lost or the user disconnects. Throws if connecting fails. */
  private async connectOnce(run: Run, device: PolarDevice, onReady: () => void): Promise<void> {
    const { id } = device;
    const subscriptions: Subscription[] = [];
    this.deviceId = id;
    try {
      await ble().connectToDevice(id, { timeout: CONNECT_TIMEOUT_MS, requestMTU: MTU });
      const lost = new Promise<void>((resolve) => {
        subscriptions.push(ble().onDeviceDisconnected(id, () => resolve()));
      });
      await ble().discoverAllServicesAndCharacteristicsForDevice(id);
      this.listener.onConnected();
      subscriptions.push(this.monitor(id, HR_SERVICE_UUID, HR_MEASUREMENT_UUID, this.listener.onHr));
      subscriptions.push(...(await this.startPpi(id)));
      onReady();
      this.phase('connected', device);
      await Promise.race([lost, run.stopped]);
      if (run.isStopped) await this.stopPpi(id);
    } finally {
      this.listener.onDisconnected();
      subscriptions.forEach((subscription) => subscription.remove());
      await ble().cancelDeviceConnection(id).catch(ignore);
    }
  }

  /** Notifications of one characteristic. Errors are ignored: a lost link is reported by onDeviceDisconnected. */
  private monitor(id: string, service: string, characteristic: string, onBytes: (bytes: Uint8Array) => void): Subscription {
    return ble().monitorCharacteristicForDevice(id, service, characteristic, (_error, update) => {
      if (update?.value) onBytes(toBytes(update.value));
    });
  }

  /** Ask for beat intervals (PPI), again and again if refused. Heart rate keeps working without them. */
  private async startPpi(id: string): Promise<Subscription[]> {
    let retry: ReturnType<typeof setTimeout> | undefined;
    const subscriptions: Subscription[] = [{ remove: () => clearTimeout(retry) }];
    const requestPpi = () =>
      ble().writeCharacteristicWithResponseForDevice(id, PMD_SERVICE_UUID, PMD_CONTROL_UUID, toBase64(START_PPI));
    try {
      // Like Polar's own SDK: listen on both characteristics before sending any command. Android runs
      // Bluetooth operations one after the other, so the write below waits for both subscriptions.
      subscriptions.push(
        this.monitor(id, PMD_SERVICE_UUID, PMD_CONTROL_UUID, (bytes) => {
          const code = parseStartPpiResponse(bytes);
          if (code === null) return;
          this.listener.onCharging(code === PMD_IN_CHARGER);
          if (code === PMD_SUCCESS || code === PMD_ALREADY_STARTED) {
            console.log('[POLAR] PPI requested; the first intervals usually take ~25 s.');
          } else {
            console.log(`[POLAR] PPI start refused, PMD error code ${code}`);
            clearTimeout(retry);
            retry = setTimeout(() => requestPpi().catch(ignore), PPI_RETRY_MS);
          }
        }),
        this.monitor(id, PMD_SERVICE_UUID, PMD_DATA_UUID, this.listener.onPpi),
      );
      await requestPpi();
    } catch (error) {
      console.warn('[POLAR] Could not start PPI, heart rate only:', error instanceof Error ? error.message : error);
    }
    return subscriptions;
  }

  /** Leave the sensor idle for the next connection. Best effort: the link may already be gone. */
  private async stopPpi(id: string): Promise<void> {
    const stopped = ble()
      .writeCharacteristicWithResponseForDevice(id, PMD_SERVICE_UUID, PMD_CONTROL_UUID, toBase64(STOP_PPI))
      .catch(ignore);
    await Promise.race([stopped, new Promise((resolve) => setTimeout(resolve, STOP_PPI_TIMEOUT_MS))]);
  }
}
