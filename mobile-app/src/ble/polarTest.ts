import { BleManager, Device, State, Subscription } from "react-native-ble-plx";
import { PermissionsAndroid, Platform } from "react-native";

export const bleManager = new BleManager();

const HR_SERVICE = "0000180d-0000-1000-8000-00805f9b34fb";
const HR_MEASUREMENT = "00002a37-0000-1000-8000-00805f9b34fb";
const SCAN_TIMEOUT_MS = 15_000;

async function requestBlePermissions(): Promise<boolean> {
  const needed =
    Number(Platform.Version) >= 31
      ? [PermissionsAndroid.PERMISSIONS.BLUETOOTH_SCAN, PermissionsAndroid.PERMISSIONS.BLUETOOTH_CONNECT]
      : [PermissionsAndroid.PERMISSIONS.ACCESS_FINE_LOCATION];
  const result = await PermissionsAndroid.requestMultiple(needed);
  return needed.every((p) => result[p] === PermissionsAndroid.RESULTS.GRANTED);
}

function waitForBluetoothOn(): Promise<void> {
  return new Promise((resolve) => {
    const sub = bleManager.onStateChange((state) => {
      if (state === State.PoweredOn) {
        sub.remove();
        resolve();
      }
    }, true);
  });
}

function scanForPolar(): Promise<Device> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      bleManager.stopDeviceScan();
      reject(new Error("No Polar found in 15 s"));
    }, SCAN_TIMEOUT_MS);
    bleManager.startDeviceScan(null, null, (error, device) => {
      if (error) {
        clearTimeout(timer);
        bleManager.stopDeviceScan();
        reject(error);
      } else if (device?.name?.startsWith("Polar")) {
        clearTimeout(timer);
        bleManager.stopDeviceScan();
        resolve(device);
      }
    });
  });
}

function parseHeartRate(base64: string): number {
  const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
  const is16Bit = (bytes[0] & 0x01) === 1; // flags bit 0: HR value is uint16
  return is16Bit ? bytes[1] | (bytes[2] << 8) : bytes[1];
}

export async function connectPolarHr(
  onHr: (bpm: number) => void,
  onStatus: (status: string) => void,
): Promise<Subscription> {
  if (!(await requestBlePermissions())) throw new Error("Bluetooth permission denied");
  await waitForBluetoothOn();
  onStatus("Scanning...");
  const found = await scanForPolar();
  onStatus(`Connecting to ${found.name}...`);
  const device = await found.connect();
  await device.discoverAllServicesAndCharacteristics();
  onStatus(`Connected to ${device.name}`);
  return device.monitorCharacteristicForService(HR_SERVICE, HR_MEASUREMENT, (error, ch) => {
    if (error) onStatus(`Error: ${error.message}`);
    else if (ch?.value) onHr(parseHeartRate(ch.value));
  });
}