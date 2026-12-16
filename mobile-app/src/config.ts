// Expo only inlines EXPO_PUBLIC_* variables written out in full, so no process.env[name] lookups here.
export const MQTT_URL = process.env.EXPO_PUBLIC_MQTT_URL || 'wss://hri.thecraceatree.com/mqtt';
export const MQTT_USERNAME = process.env.EXPO_PUBLIC_MQTT_USERNAME || undefined;
export const MQTT_PASSWORD = process.env.EXPO_PUBLIC_MQTT_PASSWORD || undefined;
