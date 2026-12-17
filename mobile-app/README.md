# Mobile app

Android app for the interview trainer: shows the live system, reads the Polar armband over Bluetooth, starts a session
and guides the user through it.
Expo (SDK 58) + TypeScript + Expo Router. It talks MQTT directly to the broker; the messages are defined in
[docs/protocol_spec.md](../docs/protocol_spec.md), the backlog is in [docs/app_plan.md](../docs/app_plan.md).

## Run it on Windows

Expo Go can't run this app, because it has no Bluetooth module for the armband. The app is built once as a
*development build*; after that, code changes load from the laptop as usual.

You need [Node.js](https://nodejs.org) 22 or newer, JDK 17 and Android Studio (for the Android SDK), and an Android
phone with USB debugging on, connected by cable. Keep the repository in a short path such as `C:\dev\hri`: the Android
build fails on long ones.

```bash
cd mobile-app
npm install
copy .env.example .env
npx expo run:android
```

This builds, installs and opens the app. Afterwards the development server is enough, with the phone on the same Wi-Fi
as the laptop: run `npx expo start`, or press **Start** under **Phone app** on the dashboard (`tools\dashboard.bat`).
The app can't load without it. Run `npx expo run:android` again after adding a package with native code or changing `app.json`.

An emulator works too, but it has no Bluetooth armband.

## Release APK

A standalone app: no laptop and no Metro. Use it for sessions and demos.

```bash
npx expo run:android --variant release
```

The first build takes about 20 minutes, later ones are much faster. It installs the app on the connected phone; the file
to share with others is
`android/app/build/outputs/apk/release/app-release.apk`.

- It replaces the development build, because both are the same app. `npx expo run:android` brings that one back.
- The values from `.env` are compiled in: check `EXPO_PUBLIC_MQTT_URL` before you build, and build again to change them.
- It is signed with Android's debug key. That is fine for installing it by hand, not for the Play Store.

## Polar armband

Press **Connect to this phone** on the Polar card. The first time, the app looks for any Polar nearby; later it connects
straight to the same armband. It reconnects by itself, and publishes `telemetry/polar` once per second on every screen.
RMSSD appears after about a minute.

Keep the app open and in front: in the background Android pauses it, and the data stops. During a session the app keeps
the screen on.

`src/sensors/polar/` is a port of [polar_reader.py](../sensory-inputs/polar-strap/polar_reader.py). `golden.test.ts`
feeds both the same Bluetooth messages and compares the results. After changing the Python signal processing, write new
reference data, then adapt the TypeScript:

```bash
cd ../sensory-inputs/polar-strap
venv\Scripts\python make_golden_fixture.py
```

| Problem | Fix |
| :--- | :--- |
| The app does not find the laptop, or loading times out | Allow Node.js through the Windows firewall for this network, or run `npx expo start --tunnel` (slower, works on university Wi-Fi and hotspots). |
| `No Polar armband found`, or it does not answer | It accepts one connection: stop the laptop reader, close Polar Flow, then switch the armband off and on. |
| A change in `.env` has no effect | Restart with `npx expo start --clear`. |

## Try it without hardware

The fusion engine runs on the server. Send it fake sensor data, from the repository folder
(setup: step A2 in [docs/demo_runbook.md](../docs/demo_runbook.md)):

```bash
python tools/launcher.py robot --only mock --mock polar,eeg,cv
```

Leave `polar` out of `--mock` while the armband is connected to the phone.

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
| `src/sensors/polar/` | Polar armband: `protocol.ts` (packets), `polarState.ts` (artifact rejection, RMSSD), `connection.ts` (Bluetooth), `PolarProvider.tsx` (publishing) |
| `src/components/` | Shared UI |
