# App phase plan: HRI Interview Coach

Living backlog (with status tracker): https://claude.ai/artifact/3QSq6CpjrVJ7cv5TJBTu5k
This file is the repo copy for coding sessions. `docs/protocol_spec.md` stays the source of truth for messages.

## Goal

By 31 Dec 2026, a user logs in on an Android phone, wears the Polar and the Crown, runs a mock interview with NAO
(or with the phone in practice mode), and gets a report saved in their history.

## Decisions

- **App:** React Native + Expo, TypeScript, Expo Router, in `mobile-app/`. Android only (physical phone or emulator).
- **The app talks MQTT directly** to `wss://hri.thecraceatree.com:443` (WebSocket + TLS). Paho's default
  WebSocket path is `/mqtt`, so the URL is probably `wss://hri.thecraceatree.com/mqtt` (verify).
- **Sensors move to the phone later.** The phone will publish the same `telemetry/polar` and `telemetry/eeg`
  envelopes as the laptop readers, so the fusion hub does not change.
  - Polar: port `sensory-inputs/polar-strap/polar_reader.py` (Heart Rate Service + PMD PPI over raw GATT) to
    `react-native-ble-plx`. No Polar SDK wrapper is needed. BLE needs an Expo development build, not Expo Go.
  - Crown: the Neurosity JavaScript SDK has React Native support.
- **Camera:** NAO head camera if the physical robot is available (eye contact = looking at the robot); otherwise
  a laptop webcam at the robot's eye height.
- **Server** keeps the broker and fusion hub, and later gains a recorder, accounts and an HTTP API
  (FastAPI) for sessions, history and reports.
- **Practice mode:** the phone plays the robot by executing `robot/command` with text-to-speech.
- **One active session at a time** (one robot).

## Architecture

```
Polar --BLE--> [ Phone (Expo app) ] <--MQTT/WSS--> [ Server: broker, fusion hub, recorder*, API+DB* ] <--MQTT--> [ Robot laptop: NAO bridge, CV ] <--NAOqi--> NAO
Crown --SDK--> [                  ] <--HTTPS*-----> [                                                   ]
                                                                                              * = not built yet
```

## Topics the app uses (contract v1)

| Topic | Direction | Use in the app |
| --- | --- | --- |
| `session/control` | app → hub | `start` (`interview_type`, `adaptive`), `stop`, `next_question` |
| `session/state` (retained) | hub → app | `phase`: idle / baseline / interview / finished; `question_index`, `question_count` |
| `affect/state` (1 Hz) | hub → app | `sources` status per sensor; `valence`, `arousal`, `stress`, `label` |
| `robot/status` (retained) | bridge → app | `state`: offline / idle / speaking / moving |

Every message uses the envelope `{v, source, device, timestamp, status, mock, data}`; `data` is `null` when
`status != "ok"`, and `null` means "not available", never 0. The app sends `source: "app"`.

## Workflow

- One branch per story: `feat/<ID>-short-name`. PR to `main`, reviewed by a teammate. Commits start with the
  story ID: `A4: typed MQTT envelopes`.
- Build against `hub-server/mock-simulator/mock_generator.py` so no hardware is needed for screens.
- A contract change goes into `docs/protocol_spec.md` in the same PR. Additive fields keep `v` at 1.
- Done = acceptance criteria shown working on Android against the real broker; no secrets committed.

## Tonight's slice (demo on 16 Dec, 10:00)

Goal: open the app on an Android phone, see the live system, start a session, watch it move through
baseline → interview, and stop it. Use Expo Go for speed; MQTT only, no BLE yet.

**F3 · Mobile project**
- [ ] `mobile-app/` Expo + TypeScript + Expo Router project; runs on Android via Expo Go.
- [ ] README: how to run it on Windows (phone via Expo Go, or emulator).
- [ ] Broker URL and optional username/password come from `EXPO_PUBLIC_*` env vars; `.env` is gitignored,
      `.env.example` is committed.

**A4 · MQTT connection layer**
- [ ] One shared client (mqtt.js over WSS; switch to `paho-mqtt` if mqtt.js won't run in Expo Go) exposed
      through a React context or small store.
- [ ] TypeScript types for every envelope the app uses; helpers to build and parse them.
- [ ] Auto-reconnect; a header badge shows connected / reconnecting / offline.
- [ ] Retained `session/state` and `robot/status` appear right after connecting.

**Home / system status (S3, simplified)**
- [ ] Cards for Polar, EEG, Camera (from `affect/state.data.sources`: ok / stale / no_signal / missing)
      and Robot (from `robot/status`).
- [ ] Current session phase from `session/state`.

**U1 · Start session (simplified, no accounts yet)**
- [ ] Pick interview type; "Start" publishes `session/control start` with `adaptive: true` (hidden from the user).
- [ ] Start is disabled while a session is running.

**U2 + U3 · Session screen**
- [ ] Baseline: 60 s countdown while `phase` is `baseline`; switches by itself when `phase` becomes `interview`.
- [ ] Interview: "Question x of n" when the hub sends it (the question bank is not built yet, so handle
      `question_count: null`), robot speaking/idle, "Next question" (sends `next_question`) and "Stop"
      with confirmation.
- [ ] A developer toggle shows live `affect/state` (stress, label, valence/arousal) for the demo. It is off
      by default, because the user must not watch their own stress in a real session.

**Stretch, only if the above is done:** start S1 (Polar on the phone) in a development build.

## Full backlog

Priority: M = Must, S = Should, C = Could. Owners by module: Polar (Adelin), EEG, CV, Robot.

| ID | Story | Pri | Owner | Depends | Key acceptance criteria |
| --- | --- | --- | --- | --- | --- |
| F1 | App spec and screen map | M | All | none | `docs/app_spec.md`: every screen, its data, its topic/endpoint; flow diagram; team-approved |
| F2 | Contract update for the app phase | M | Polar + Robot | F1 | One active session; `user_id`; robot target `nao`/`phone`; `question_text` in `session/state`; HTTP API spec; additive only |
| F3 | Mobile repo and dev build | M | EEG | none | Expo TS project; dev build on emulator + phone; tsc/ESLint/Prettier in CI; Windows README |
| F4 | Spike: MQTT over WSS + Polar BLE on a phone | M | Polar | F3 | Phone receives retained `session/state`, publishes a test envelope; reads HR + one PMD PPI frame; findings note |
| B1 | Broker auth and ACLs | M | Polar | F2 | No anonymous access; service accounts with ACLs; app users get creds via API; scripts read creds from `.env` |
| B2 | Accounts API | M | CV | F2 | FastAPI + DB over HTTPS; register/login (JWT + refresh)/me/delete; hashed passwords; delete removes all user data |
| B3 | Session API, one active session | M | Robot | F2, B2 | `POST /sessions` → `session/control` with `user_id`; adaptive assigned server-side; 409 when busy; auto-finish after 10 min without telemetry |
| B4 | Session recorder | M | CV | F2 | Stores every envelope with receive time + `session_id`; keeps `mock`; reconnects after broker restart |
| B5 | Report generation | M | CV | B4, B6 | `GET /sessions/{id}/report`: baseline, stress timeline, per-question stress, eye contact %, interventions, recovery, went well / to work on; missing = null + reason; < 5 s |
| B6 | Question bank and interview flow | M | Robot | F2 | ≥ 2 types × ≥ 8 questions in JSON/YAML; hub sends `say` per question; `next_question` advances; interventions wait for robot idle; non-adaptive = no interventions |
| B7 | Server deployment and backups | S | Polar | B2, B4 | Services start on boot; health checks; nightly DB backup to OMV, restore tested |
| A1 | Login and registration | M | EEG | F3, B2 | Register/login/logout; tokens in `expo-secure-store`, refresh on 401; plain-word errors |
| A2 | Consent and data deletion | M | EEG | A1 | Consent before any sensor connects, version stored; states data, purpose, retention; withdraw stops recording; delete account |
| A3 | Navigation, settings, permissions | M | EEG | F3 | Tabs Home/History/Settings; paired Polar, Neurosity login, env switch; Android permissions explained |
| A4 | MQTT connection layer | M | Polar | F4 | Shared typed client; backoff reconnect + status in UI; retained topics on connect; envelope unit tests |
| S1 | Polar on the phone | M | Polar | F4, A4 | ble-plx: HR service + PMD PPI; same artifact rejection/RMSSD as Python (golden test ±0.1 ms); 1 Hz publish; `no_signal` within 10 s off-arm; reconnect within 10 s |
| S2 | Crown on the phone | M | EEG | A3, A4 | Neurosity JS SDK; bands, F5/F6 alpha, `faa`, calm/focus per contract; 1 Hz; `no_signal` on poor quality; tested on university Wi-Fi |
| S3 | Device check screen | M | EEG | S1, S2 | Polar/Crown/camera/robot status; Start needs Polar + robot ok, warns for missing Crown/camera |
| U1 | Start session screen | M | Robot | B3, S3 | Interview type + robot (NAO/phone); adaptive hidden; 409 → "robot is busy" |
| U2 | Baseline screen | M | Robot | U1 | 60 s countdown from `session/state`; auto-switch on `interview` |
| U3 | Interview screen | M | Robot | B6, U2 | Question x of n + text; robot state; Next only when robot idle; Stop with confirm; no live stress for the user |
| U4 | Keep streaming with the screen locked | M | Polar | S1 | Foreground service; 30 min locked without gaps; tested with battery saver on and off |
| R1 | Session history | M | EEG | A1, B3 | Own sessions newest first; pull to refresh; empty state; never another user's data |
| R2 | Report screen | M | CV | B5, R1 | Stress chart with question markers + interventions; per-question stress, HR/RMSSD vs baseline, eye contact; missing labelled; < 3 s |
| C1 | Spike: NAO camera frames to CV | S | CV + Robot | none | `ALVideoDevice` top camera ≥ 5 fps; frames only on the LAN; CV input set by config; decision written down |
| C2 | Webcam fallback setup | M | CV | B1 | Webcam at robot eye height, documented; CV publishes `telemetry/cv` with its own broker account |
| C3 | Eye contact (`gaze_on_target`) | M | CV | C1 or C2 | Head pose/gaze vs camera, thresholds documented; ≥ 85% correct on a labelled 2-min clip; used in report |
| P1 | Phone as robot (TTS) | S | Robot | A4, B6 | For robot `phone`: app runs `robot/command` with `expo-speech`, publishes `robot/status` (`phone_tts`); works with bridge off |
| P2 | Practice session end to end | S | Robot | P1, B5 | Polar-only practice session gives a full report; marked and excluded from the study |
| I1 | End-to-end test with all hardware | M | All | all M | Adaptive, non-adaptive and practice sessions with real hardware, all in history with reports; bugs filed |
| I2 | Demo runbook and rehearsal | M | All | I1 | Runbook rewritten for the app; timed rehearsal; backup video |
| I3 | Pilot: adaptive vs non-adaptive | C | All | I1 | ≥ 4 participants, counterbalanced; one-page comparison of stress peaks and recovery |

## Timeline

| Milestone | Date | Must work |
| --- | --- | --- |
| M1 | 2 Dec | F4 spike, F2 contract update, F1 app spec |
| M2 | 9 Dec | Polar + Crown stream from the phone (S1, S2); broker auth + accounts (B1, B2) |
| M3 | 16 Dec | Full session from the app, login to stop (B3, B6, U1–U3); recorder stores it (B4) |
| Freeze | 23 Dec | Report + history (B5, R1, R2), consent (A2), eye contact (C3); bug fixes only after this |
| M5 | 31 Dec | End-to-end test with all hardware; demo rehearsed (I1, I2) |

The team is behind M1–M2, so tonight's slice pulls the visible parts of F3, A4, S3 and U1–U3 forward, without
accounts or BLE.
