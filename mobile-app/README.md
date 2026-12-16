# Mobile app

Android app for the interview trainer: shows the live system, starts a session and guides the user through it.
Expo (SDK 58) + TypeScript + Expo Router. It talks MQTT directly to the broker; the messages are defined in
[docs/protocol_spec.md](../docs/protocol_spec.md), the backlog is in [docs/app_plan.md](../docs/app_plan.md).

## Run it on Windows

You need [Node.js](https://nodejs.org) 22 or newer, and an Android phone with **Expo Go** from the Play Store.

```bash
cd mobile-app
npm install
copy .env.example .env
npx expo start
```

**Phone:** connect it to the same Wi-Fi as the laptop, open Expo Go and scan the QR code from the terminal.

**Emulator:** start a device from Android Studio's Device Manager, then press `a` in the terminal.

| Problem | Fix |
| :--- | :--- |
| Expo Go stays on "Opening project" or times out | Allow Node.js through the Windows firewall for this network, or run `npx expo start --tunnel` (slower, works on university Wi-Fi and hotspots). |
| "Project is incompatible with this version of Expo Go" | Update Expo Go, or install the matching version from https://expo.dev/go. |
| A change in `.env` has no effect | Restart with `npx expo start --clear`. |

## Try it without hardware

The fusion engine runs on the server. Send fake sensor data from `hub-server/mock-simulator`
(setup: step A2 in [docs/demo_runbook.md](../docs/demo_runbook.md)):

```bash
python mock_generator.py
```

## Configuration

`EXPO_PUBLIC_MQTT_URL`, `EXPO_PUBLIC_MQTT_USERNAME` and `EXPO_PUBLIC_MQTT_PASSWORD` in `.env` (gitignored).
They are compiled into the app and readable by anyone who has it, so use a limited broker account only.

## Checks

```bash
npm run typecheck
npm test
```

## Structure

| Path | What |
| :--- | :--- |
| `src/app/` | Screens; every file is a route |
| `src/mqtt/contract.ts` | Types, builders and parsers for the MQTT envelopes |
| `src/mqtt/HubProvider.tsx` | The one MQTT client; screens read it with `useHub()` |
| `src/mqtt/hubState.ts` | How incoming messages change the app's state (pure, unit-tested) |
| `src/components/` | Shared UI |
