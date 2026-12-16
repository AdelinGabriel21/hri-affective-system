import { Stack } from 'expo-router';
import { StatusBar } from 'expo-status-bar';

import { ConnectionBadge } from '@/components/ConnectionBadge';
import { KeepScreenOn } from '@/components/KeepScreenOn';
import { HubProvider } from '@/mqtt/HubProvider';
import { PolarProvider } from '@/sensors/polar/PolarProvider';
import { colors } from '@/theme';

export default function RootLayout() {
  return (
    <HubProvider>
      <PolarProvider>
        <KeepScreenOn />
        <StatusBar style="dark" />
        <Stack
          screenOptions={{
            headerRight: () => <ConnectionBadge />,
            headerShadowVisible: false,
            headerStyle: { backgroundColor: colors.background },
            headerTintColor: colors.text,
            contentStyle: { backgroundColor: colors.background },
          }}
        >
          <Stack.Screen name="index" options={{ title: 'Interview Coach' }} />
          <Stack.Screen name="start" options={{ title: 'New session' }} />
          <Stack.Screen name="session" options={{ title: 'Session' }} />
        </Stack>
      </PolarProvider>
    </HubProvider>
  );
}
