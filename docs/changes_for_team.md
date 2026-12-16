# Changes for the team, before the first NAO interview

We checked every module against [protocol_spec.md](protocol_spec.md). The message format was already right everywhere.
What changed are small fixes for things that could go wrong during a real session.

**For everyone**

- Get the new code and run your module once before we meet.
- Start modules from the dashboard: double-click `tools\dashboard.bat`, then press **Start** next to your module. It
  needs Python 3.11 or newer. Running your module by hand still works as before.
- The plan for the day is [demo_runbook.md](demo_runbook.md), section E.

## Computer vision (Andreea)

| What changed | Why |
| :--- | :--- |
| `gaze_on_target` is now `true`/`false` instead of always `null`: a frontal face with both eyes visible, near the middle of the picture | The contract has had this field from the start. It is **approximate**: it does not follow the pupils, and a blink gives one `false`. It only uses OpenCV, which you already have |
| The module keeps trying to reach the broker | If the broker was not reachable at the start, it ran without ever sending anything |
| If the camera stops delivering, it sends `no_signal` | It analysed the last picture again and again, so an old face looked like live data |
| If the emotion model fails, it sends `status: "error"` | It sent nothing, so nobody could see why |
| If there is no camera, it ends with an error code | The launcher can now try again |

**You need to do:** nothing required. Put the webcam at the robot's eye height, next to its head, otherwise
`gaze_on_target` means nothing.

Optional, in `.env`: `GAZE_ON_TARGET=false` switches it off (it is sent as `null` again). Default: on.

Tested: two portrait photos in 48 sizes, brightness and noise levels gave `true` in 43 (the misses were the person with
glasses), and 0 of 48 with the eyes covered. It sends 3.7 to 4 messages per second.

## EEG (Diana)

| What changed | Why |
| :--- | :--- |
| `eeg_reader.js`: messages that could not be sent are dropped | After a lost connection they all arrived at once, and the hub took the old values for new ones |
| `eeg_reader.js`: reads `MQTT_USERNAME` and `MQTT_PASSWORD` from `.env` | Needed as soon as the broker asks for a login. Empty is fine today |
| The dashboard does not start the reader while a `NEUROSITY_...` value is empty | Without the device ID the reader sends simulated data, which must not end up in a real session. `node eeg_reader.js` by hand still simulates |

**You need to do**, on the laptop that will run the Crown:

1. Use the JavaScript reader from now on. `eeg_reader.py` was not changed, and the dashboard doesn't use it.
2. In `sensory-inputs/eeg-crown`, run `npm install` once (Node.js 20 or newer). `setup.bat` only prepares the Python version.
3. Fill in `.env` (copy `.env.example` if you don't have one): `NEUROSITY_DEVICE_ID`, `NEUROSITY_EMAIL`,
   `NEUROSITY_PASSWORD`. Never commit this file.
4. Try it once with the Crown on your head. We could only test the simulated mode.

## Robot (Alisa)

| What changed | Why |
| :--- | :--- |
| New: `check_robot.py` (`run.bat check`, or **Check robot** on the dashboard). It says a sentence, plays every animation, tests "stop", and lists what failed | Shows within a minute what works on the physical NAO. It also warns about the language, the battery and Autonomous Life |
| If a NAOqi call fails while speaking, the bridge reports `idle` | It stayed on `speaking`, and the interview stood still for 60 s |
| If the connection to the robot is gone, the bridge reports `offline` and ends with an error code | The launcher restarts it, and the hub repeats the question |
| `last_command_id` changes only when a command really starts | With two commands in a row, the first `idle` carried the id of the second one |
| An unknown animation tag is printed | Before, the robot just stood straight, without a hint |
| `.env`: `MQTT_USERNAME` and `MQTT_PASSWORD` | Needed as soon as the broker asks for a login. Empty is fine today |
| `run.sh` says so when Choregraphe is not running | It ended without any message |

**You need to do:**

1. In `robot-nao/.env`, for the physical robot: `NAO_IP` (press the chest button once), `NAO_PORT="9559"`,
   `NAO_DEVICE_NAME="nao6"`.
2. Run **Check robot** before the bridge, never at the same time.
3. Switch off Autonomous Life, and set the robot's language to English.

Confirmed with a simulated NAOqi and a real broker: `speaking`, then `idle` with the right `last_command_id`, and the
broker publishes `offline` by itself when the bridge dies. It was not tested on the physical NAO yet.

## Hub and Polar (Adelin)

| What changed | Why |
| :--- | :--- |
| Dashboard, launcher and a live preflight in `tools/` | One place to start everything and to see what is missing |
| The Polar is read by the phone app | No laptop Bluetooth. The laptop reader is only the fallback, never both at once |

**To do:** merge, then update the server and install the recorder (runbook, step E1). The server still runs a version
without the interview questions.
