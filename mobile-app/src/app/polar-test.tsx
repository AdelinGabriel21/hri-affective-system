import { useState } from "react";
import { Button, Text, View } from "react-native";
import { connectPolarHr } from "../ble/polarTest";

export default function PolarTest() {
  const [status, setStatus] = useState("Idle");
  const [bpm, setBpm] = useState<number | null>(null);

  const start = async (): Promise<void> => {
    try {
      await connectPolarHr(setBpm, setStatus);
    } catch (e) {
      setStatus(`Error: ${(e as Error).message}`);
    }
  };

  return (
    <View style={{ flex: 1, alignItems: "center", justifyContent: "center", gap: 16 }}>
      <Text>{status}</Text>
      <Text style={{ fontSize: 64 }}>{bpm ?? "--"}</Text>
      <Text>bpm</Text>
      <Button title="Connect Polar" onPress={start} />
    </View>
  );
}