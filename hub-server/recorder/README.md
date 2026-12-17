# Session recorder

Stores every message on the contract topics (`telemetry/#`, `affect/#`, `robot/#`, `session/#`) in one SQLite file,
exactly as received, and keeps a list of the sessions. Needed for the reports later, and to check a test right away.

## Install on the server

The recorder runs in the LXC next to Mosquitto, from the repo in `/opt/hri-affective-system`. As root:

```bash
cd /opt/hri-affective-system && git pull
cd hub-server/recorder
python3 -m venv venv
venv/bin/pip install -r requirements.txt
cp .env.example .env
cp hri-recorder.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now hri-recorder
```

`journalctl -u hri-recorder -f` should show `Connected (Success)`. The broker address in `.env` is the LAN one
(`192.168.1.220:1883`). After a later `git pull`, run `systemctl restart hri-recorder`.

## Check a recording

```bash
cd /opt/hri-affective-system/hub-server/recorder
venv/bin/python summarize.py                  # latest sessions
venv/bin/python summarize.py <session_id>     # the app shows the id when the session is finished
```

A good recording has `session/state`, `affect/state` and `robot/command`, every sensor that was worn, and no gaps.

## What is stored

| Table | Columns |
| :--- | :--- |
| `messages` | `received_at`, `topic`, `session_id`, `source`, `status`, `mock`, `payload` (the JSON as received) |
| `sessions` | `session_id`, `interview_type`, `adaptive`, `started_at`, `finished_at` (empty if the hub never finished it) |

- `session_id` comes from the message itself, otherwise from the session that is running. Messages between
  sessions have none; that includes the `start` command, which comes just before its session exists.
- `mock = 1` marks simulated data, so it can be left out of the analysis.
- After a broker restart the recorder reconnects by itself. Messages sent in the meantime are lost and show up as
  a gap in `summarize.py`.
- The file contains biometric data. The service keeps it in `/var/lib/hri-recorder`, readable by root only.
- The hub publishes every second even without a session, about 25 MB per day. To shrink the file
  (`apt install sqlite3` once):
  `sqlite3 /var/lib/hri-recorder/sessions.db "DELETE FROM messages WHERE session_id IS NULL; VACUUM;"`

Tests (no broker needed): `python -m unittest test_recorder`
