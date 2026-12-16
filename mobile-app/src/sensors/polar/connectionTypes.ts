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
  onHr: (bytes: Uint8Array) => void;
  onPpi: (bytes: Uint8Array) => void;
}
