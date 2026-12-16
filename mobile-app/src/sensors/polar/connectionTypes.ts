export type ConnectionPhase = 'off' | 'bluetooth_off' | 'searching' | 'connecting' | 'connected' | 'reconnecting';

export interface PolarDevice {
  /** Bluetooth address on Android */
  id: string;
  name: string;
}

export interface PolarListener {
  onPhase: (phase: ConnectionPhase, device: PolarDevice | null) => void;
  onConnected: () => void;
  onDisconnected: () => void;
  /** The armband measures nothing while it sits on the charger */
  onCharging: (charging: boolean) => void;
  onHr: (bytes: Uint8Array) => void;
  onPpi: (bytes: Uint8Array) => void;
}
