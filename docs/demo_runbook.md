# Demo runbook

How to bring the whole system up, rehearse it, and present it. Section E is the test plan for the physical NAO.

## Quick start: the launcher

One command starts several services, from the repository folder (Python 3.11 or newer, no packages needed):

```bash
python tools/launcher.py check        # preflight: is everything sending?
python tools/launcher.py robot        # real run: NAO bridge, computer vision, EEG
python tools/launcher.py dev          # practice: fake sensors and robot, hub and recorder on this laptop
```

**Ctrl+C** stops everything the launcher started. A service that crashes is restarted after 3 s, at most 3 times.
The output of each one is also in `logs/<service>.log`.

| To | Add |
| :--- | :--- |
| Run only your own module | `robot --only cv` (several: `--only nao,cv`) |
| Leave one out | `robot --except eeg` |
| Fake a sensor; its real reader is left out | `robot --mock eeg` |
| Read the Polar on the laptop, if the phone can't | `robot --with polar`, and press **Disconnect** on the Polar card in the app |

**Before every session**, run `check`. It listens for 5 s and lists the hub, `session/state`, `robot/status` and each
sensor with its status. Go on when it says `Ready for a session.` It also notices two senders on one sensor topic, and
a second fusion engine. `check dev` does the same for the local broker.

**Once per laptop:** each module's own setup (step A3). `dev` also needs a local broker, because the server's fusion
engine already uses the public one: `winget install EclipseFoundation.Mosquitto`. If something is missing, the launcher
says what and starts nothing. Services, folders and interpreters are listed in `tools/services.toml`.

## Who runs what

| Person | Laptop runs | Folder |
| :--- | :--- | :--- |
| Adelin | Polar through the app on the phone (laptop Polar reader as fallback), hub monitor, session control, mock generator. **Goes on the projector.** | `sensory-inputs/polar-strap`, `hub-server/tools`, `hub-server/mock-simulator` |
| Alisa | Choregraphe + robot bridge (on the projector laptop, so the robot is visible) | `robot-nao` |
| Andreea | Computer vision (webcam window) | `sensory-inputs/computer-vision` |
| Diana | Neurosity Crown reader | `sensory-inputs/eeg-crown` |
| Server | Mosquitto + fusion engine, always on | `hub-server/fusion-engine` |


## Three rules

1. **Only one fusion engine at a time.** It runs on the server. Never start a second one on a laptop while the server's is running.
2. **Never mock a sensor that is running for real.** The hub would average real and fake data.
3. **Start a session before the mock scenario.** The session resets the baseline; see part 2.

---

## A. Once, before the rehearsal (Adelin)

### A1. Fusion engine on the server

The server needs the latest `main`, which includes `install_service.sh`. On the server (the LXC with Mosquitto):

```bash
sudo apt install -y git
sudo git clone https://github.com/AdelinGabriel21/hri-affective-system.git /opt/hri-affective-system
sudo bash /opt/hri-affective-system/hub-server/fusion-engine/install_service.sh
```

Expected ending: `[SUCCESS] hri-fusion-engine is running` and `Connected to broker (Success)`.

It now starts with the server and restarts itself after a crash. Useful commands:

| What | Command |
| :--- | :--- |
| Is it running? | `systemctl status hri-fusion-engine` |
| Live logs | `journalctl -u hri-fusion-engine -f` |
| Update after a merge | `cd /opt/hri-affective-system && sudo git pull && sudo bash hub-server/fusion-engine/install_service.sh` |
| Restart (also resets the baseline) | `sudo systemctl restart hri-fusion-engine` |

**Check:** in MQTT Explorer, `affect/state` updates once per second, and `session/state` shows `"phase": "idle"`.

**If the server is not reachable,** run the fusion engine on Adelin's laptop instead. Use it only while the server's is off (rule 1). In `hub-server/fusion-engine`, create `.env`:

```ini
MQTT_HOST="hri.thecraceatree.com"
MQTT_PORT=443
MQTT_USE_WSS=true
BASELINE_SECONDS=60
```

Then run it with the Polar venv, which already has the packages:

```bash
..\..\sensory-inputs\polar-strap\venv\Scripts\python fusion_engine.py
```

### A2. Mock generator `.env` (Adelin's laptop)

In `hub-server/mock-simulator`:

```bash
copy .env.example .env
```

The tools in `hub-server/tools` need no setup: their default is the public broker. Run them with the Polar venv, which has the two packages they need (`paho-mqtt`, `python-dotenv`).

### A3. Each person, on their own laptop

```bash
git pull
```

Run the setup script of your module once if you haven't: `setup.bat` in your folder. In `robot-nao` it also configures WSL.

---

## B. Rehearsal (everyone, about 20 minutes)

Screen-record the whole rehearsal. It's the backup if the live demo fails.

### B1. Start the modules (any order)

| Who | Command (in the module folder) | It works when |
| :--- | :--- | :--- |
| Adelin | App on the phone: **Connect to this phone** on the Polar card. Fallback, never at the same time: `venv\Scripts\python polar_reader.py` | Heart rate within seconds, RMSSD after about 1 minute |
| Andreea | `venv\Scripts\python vision_affect.py` | The webcam window shows the emotion and valence/arousal; `NO FACE` when you leave |
| Diana | `.venv\Scripts\python eeg_reader.py` | `FAA: .. Calm: .. Focus: ..` lines. An empty `NEUROSITY_DEVICE_ID` in `.env` runs it in mock mode |
| Alisa | Open Choregraphe and wait for the 3D robot, then `.\run.bat` | `Conectat cu succes la NAOqi!`, then `Conectat la broker` |

### B2. Check the live data (hub monitor, Adelin)

In `hub-server/tools`, start the monitor and leave it running:

```bash
..\..\sensory-inputs\polar-strap\venv\Scripts\python hub_monitor.py
```

Every second it prints two lines: what each sensor sends, and what the fusion engine concludes. Check:

- [ ] the first line shows values for `POLAR`, `EEG` and `CV`
- [ ] the `HUB ->` line ends with `[polar:ok eeg:ok cv:ok]`
- [ ] `ROBOT status: idle` appeared when the monitor started
- [ ] Take the Polar off: `POLAR` changes to `no data` within about 10 s

MQTT Explorer (`hri.thecraceatree.com`, port `443`, `ws://`, encryption on, basepath `mqtt`) still works for looking at the raw messages.

Robot check: `.\run.bat send` in a second terminal in `robot-nao`. The robot opens its arms, and the text appears in Choregraphe under View → Dialog.

### B3. Part 2: the robot reacts on its own (mock scenario)

Keep the robot bridge and the hub monitor running; put the monitor next to Choregraphe on the projector.

1. **Stop** Polar, CV and EEG with Ctrl+C (rule 2).
2. **Start a session** (Adelin, in `hub-server/tools`). The monitor shows `SESSION phase: baseline`:

   ```bash
   ..\..\sensory-inputs\polar-strap\venv\Scripts\python session_control.py start
   ```

3. **Immediately** start the mock (Adelin, in `hub-server/mock-simulator`):

   ```bash
   ..\..\sensory-inputs\polar-strap\venv\Scripts\python mock_generator.py
   ```

4. Expected: 60 s of `CALM`/`NEUTRAL` while the baseline is recorded. Then `SESSION phase: interview`: the robot says its intro and asks the first question. The stress episode starts at the same time, so the label changes to `STRESSED` within a few seconds. As soon as the robot has finished speaking, it opens its arms and says *"Take your time. Let's take a deep breath before we continue."* The next stress episode comes 2 minutes later. `session_control.py next_question` (or the app) asks the next question.
5. **Stop:** Ctrl+C on the mock, then:

   ```bash
   ..\..\sensory-inputs\polar-strap\venv\Scripts\python session_control.py stop
   ```

Without a robot or Choregraphe, run `fake_robot.py` in `hub-server/tools` instead of the bridge: the interview only moves on while a robot is connected.

For the research comparison later, `session_control.py start --non-adaptive` starts the same session with a robot that does not react.

---

## C. The presentation (about 10 minutes)

| Time | What | Who |
| :--- | :--- | :--- |
| 0–2 min | The idea: interview trainer, NAO adapts to stress from EEG + heart + face. Architecture slide: sensors → MQTT broker → fusion engine → robot (app later). One shared message contract, which is why four people could build independently. | Adelin |
| 2–5 min | **Live part 1:** each module running, and the hub monitor showing all three sensors arriving. Polar on the arm: HR + RMSSD, then take it off and it reports `no_signal`, because optical sensors produce fake beats off the skin. Camera: emotion + valence/arousal. Crown: FAA, calm, focus. | Adelin, Andreea, Diana |
| 5–8 min | **Live part 2:** start a session, run the scripted stress scenario, and the robot reacts by itself. While the baseline is recorded, explain it: the hub learns this person's resting heart rate and calm score, because 80 bpm is calm for one person and stressful for another. Then point at the monitor as stress climbs to `STRESSED`, and at the robot a few seconds later. Say clearly that this part uses simulated sensor data. | Alisa, Adelin |
| 8–10 min | Next steps: question bank + interview flow, session recorder and final report, mobile app, physical NAO. Research question: does an adaptive robot help people calm down? (Adaptive vs non-adaptive sessions, already in the session message as `"adaptive"`.) | Everyone |

Before you start: Choregraphe open with the robot visible, the bridge running, the hub monitor running, the Polar worn for at least a minute (baseline), and the recording from last night ready.

---

## D. If something goes wrong

| Symptom | Fix |
| :--- | :--- |
| App: `The armband does not answer` or `No Polar armband found` | It accepts only one connection: stop the laptop reader and close Polar Flow/Beat. Then switch the armband off and on. |
| Laptop Polar: `No Bluetooth devices seen at all` | Win + A → Bluetooth off, wait 5 s, on. |
| Laptop Polar: `Not found among N nearby devices` | Close Polar Flow/Beat on your phone; check that the armband is on. |
| Choregraphe stuck on "loading 3D modules" | Task Manager: end every `choregraphe-bin`, `choregraphe_launcher`, `naoqi-bin`, `naoqi-service`, then reopen. |
| Robot: `virtual robot is not running` | Choregraphe isn't open yet, or is still loading. |
| Robot: `Future canceled` | You ran Python directly; use `.\run.bat`. |
| Robot looks like it fell over in the 3D view | A display glitch only (no physics). Click Stand in the posture library. |
| The monitor prints no `HUB ->` lines | The fusion engine isn't running. On the server: `systemctl status hri-fusion-engine`, `journalctl -u hri-fusion-engine -f`. |
| A source shows `stale` in the `HUB ->` line | That module stopped publishing: check its terminal. |
| The robot doesn't react in part 2 | Check that the monitor showed `SESSION phase: interview` and `ROBOT status: idle`; wait for the next stress episode (2 min). |
| University Wi-Fi blocks something | Everything uses port 443 (WSS); fall back to a phone hotspot. The Crown also needs internet. |
| The app shows "The robot is not connected" | The bridge is down: check its terminal. The interview waits and repeats the question when the robot is back. |
| `next_question` does nothing | The hub ignores it while the robot speaks. The reason is in `journalctl -u hri-fusion-engine -f`. |
| A session does not start | The question file is broken or missing. The hub's log says what is wrong; check it with `python interview.py` in `hub-server/fusion-engine`. |

---

## E. Robot test: first interview on the physical NAO

Goal: one adaptive and one non-adaptive interview from intro to closing line, both recorded without gaps.

### E1. Network

| Device | Needs | How |
| :--- | :--- | :--- |
| Bridge laptop | The NAO **and** the internet: the broker is reached over `wss`, port 443 | The NAO's network if it has internet. Otherwise Wi-Fi for the NAO, plus a cable or USB tethering for the internet. |
| Phone | Internet only, its own hotspot is fine | Install the release APK ([mobile-app/README.md](../mobile-app/README.md#release-apk)): it runs without a laptop. |
| Sensor and monitor laptops | Internet only | Any network |
| Server | Nothing to do | Always on |

In `robot-nao/.env` on the bridge laptop, set the robot's address (press the chest button once and it says its IP):

```ini
NAO_IP="<IP the robot says>"
NAO_PORT="9559"
NAO_DEVICE_NAME="nao6"
```

### E2. Before the first session

On the server, after this branch is merged into `main`:

```bash
cd /opt/hri-affective-system && sudo git pull && sudo bash hub-server/fusion-engine/install_service.sh
```

Then install the recorder once: [hub-server/recorder/README.md](../hub-server/recorder/README.md).

At the robot:

- [ ] It stands on a flat floor, with an arm's length of free space around it, and someone stays within reach
- [ ] Autonomous Life is off (heart button in Choregraphe), otherwise it moves and talks by itself
- [ ] Its language is English, and the volume is right for the room
- [ ] Choregraphe's virtual robot and `fake_robot.py` are closed: only one robot may listen to the broker

### E3. Start order

| # | What | Where | It works when |
| :--- | :--- | :--- | :--- |
| 1 | Broker and hub | Server: `systemctl status hri-fusion-engine` | `active (running)` and `Connected to broker (Success)` |
| 2 | Recorder | Server: `journalctl -u hri-recorder -n 3` | `Connected (Success)` |
| 3 | Hub monitor | `hub-server/tools`: `python hub_monitor.py` | A `HUB ->` line every second |
| 4 | Robot connection | `robot-nao`: `.\run.bat test` | The robot wakes up |
| 5 | Robot bridge | `robot-nao`: `.\run.bat`, leave it running | Monitor: `ROBOT status: idle` |
| 6 | App, with the armband | Phone: **Connect to this phone** on the Polar card, and leave the app open | `Connected`, robot `Ready`, a live heart rate |
| 7 | Other real sensors, if used | `python tools/launcher.py robot --only cv,eeg` | Monitor: that sensor is `ok` |
| 8 | Preflight | `python tools/launcher.py check` | Every part you use is `OK`; sensors you mock later still say `FAIL` |

The mock generator starts later, right after the session, so that its calm first minute is the baseline. If a real
sensor is running, mock only the others, for example `python mock_generator.py --sources eeg,cv`.

### E4. Session 1: adaptive

1. App: **Start a session** → **Start**. Then start the mock generator.
2. After 60 s the robot says the intro and asks question 1. Check:
   - [ ] The app shows "Question 1 of 6" with the text the robot is saying
   - [ ] **Next question** is disabled while the robot speaks, and works once it is done
   - [ ] The robot never starts a sentence before the previous one is finished
3. Answer each question for about 20 s, then press **Next question**.
   - [ ] The robot steps in at least once during a stress episode (with the mock: right after the interview starts, then every 2 minutes), and never twice within 30 s
4. After question 6, press **Finish the interview**.
   - [ ] The robot says the whole closing line, and only then the app shows "Session finished"
5. Write down the session ID from the app. Stop the mock generator.

### E5. Session 2: non-adaptive

The app always starts adaptive sessions, so start this one from `hub-server/tools`:

```bash
python session_control.py start --non-adaptive
```

Start the mock generator again, and tap **Open the running session** in the app. Same steps as before, but:

- [ ] The robot only says the intro, the questions and the closing line, even during a stress episode

Do a short third session to test the emergency case: press **Stop the session** while the robot is speaking.

- [ ] The robot falls silent right away and returns to its standing pose

### E6. Check the recordings

On the server, in `/opt/hri-affective-system/hub-server/recorder`:

```bash
venv/bin/python summarize.py
venv/bin/python summarize.py <session_id>
```

For both sessions:

- [ ] `Finished` has a time, and `Duration` matches what you saw
- [ ] `robot/command` is 8 for the non-adaptive session (intro, 6 questions, closing), and 8 plus the interventions for the adaptive one
- [ ] Every sensor you used has messages
- [ ] No gaps in `affect/state`

If something looks wrong, note the time: `journalctl -u hri-fusion-engine --since "14:30"` shows what the hub did.
