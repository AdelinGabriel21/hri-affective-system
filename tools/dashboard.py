"""The launcher with buttons: start, stop and watch everything in the browser.

    tools\\dashboard.bat                 double-click, opens http://127.0.0.1:8765
    python tools/dashboard.py [--no-browser] [--port 8765]

Closing this window (or Ctrl+C in it) stops everything that was started from the dashboard.
Services, profiles and tasks come from tools/services.toml. Needs Python 3.11+, no packages.
"""
import argparse
import json
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from launcher import (RESTART_SECONDS, SENSORS, WINDOWS, Service, Supervisor, build_service, load_config,
                      port_open, preflight_service, prepare_process)

HOST = "127.0.0.1"  # this computer only: whoever can open the page can move the robot
PORT = 8765
PAGE = Path(__file__).with_name("dashboard.html")
TICK_SECONDS = 0.2
PREFLIGHT_MAX_AGE = 5  # an older report means that the watcher is stuck
EXTERNAL_CHECK_SECONDS = 3
# Groups next to the profiles, and where services.toml describes them. They can run together with either profile.
OTHER_GROUPS = {"task": "tasks", "app": "app"}


class Refused(Exception):
    """An action that makes no sense now; the text is shown on the page."""


class Dashboard:
    """All services of all profiles, and what the buttons do.

    Keys are "<profile>/<service>", "task/<task>" or "app/<service>".
    """

    def __init__(self, config: dict):
        self.config = config
        self.profile = "robot"  # the one that was started last; decides which broker the preflight watches
        self.lock = threading.RLock()
        self.epoch = 0  # changes with "stop all", so that a start still on its way gives up
        self.supervisor = Supervisor(self.on_line, self.on_info)
        self.notes: list[str] = []
        self.preflight: tuple[float, list[dict]] = (0.0, [])
        self.services = {f"{p}/{name}": self.build(p, name) for p in config["profiles"] for name in self.names(p)}
        self.services |= {f"{g}/{name}": self.build(g, name) for g, section in OTHER_GROUPS.items()
                          for name in config[section]}
        self.watcher = self.start_watcher()
        threading.Thread(target=self.supervise, daemon=True).start()

    # --- What exists ---

    def names(self, profile: str) -> list[str]:
        spec = self.config["profiles"][profile]
        names = [*spec["services"], *spec.get("optional", [])]
        return names if "mock" in names else [*names, "mock"]

    def spec(self, key: str) -> dict:
        group, name = key.split("/")
        return self.config[OTHER_GROUPS.get(group, "services")][name]

    def build(self, group: str, name: str, mock: list[str] = ()) -> Service:
        if group in OTHER_GROUPS:
            service = (preflight_service(self.config, self.profile) if name == "preflight"
                       else build_service(name, self.spec(f"{group}/{name}"), {}))
            if group == "task":
                service.max_restarts = 0  # "found problems" is a result, not a crash
            return service
        profile = self.config["profiles"][group]
        return build_service(name, self.config["services"][name], profile.get("env", {}), mock)

    def running(self, group: str | None = None) -> list[str]:
        return [key for key, service in list(self.services.items())
                if (service.active or service.state == "external") and key.split("/")[0] == (group or key.split("/")[0])]

    # --- Background ---

    def start_watcher(self) -> Service:
        """The live preflight: broker_check.py for the broker of the current profile."""
        watcher = preflight_service(self.config, self.profile, "--watch")
        watcher.name, watcher.log_file = "live preflight", False
        if not watcher.problems:
            self.supervisor.start(watcher)
        return watcher

    def check_external(self) -> None:
        """Notice that something started elsewhere, for example in a terminal, has ended."""
        for service in list(self.services.values()):
            if service.state == "external" and not port_open(service.port):
                service.state = "stopped"

    def supervise(self) -> None:
        next_check = 0.0
        while True:
            if time.monotonic() > next_check:
                self.check_external()
                next_check = time.monotonic() + EXTERNAL_CHECK_SECONDS
            for service in [*self.services.values(), self.watcher]:
                self.supervisor.tick(service)
            if self.watcher.state == "crashed":  # it must always run, so it has no restart limit
                time.sleep(RESTART_SECONDS)
                self.supervisor.start(self.watcher)
            time.sleep(TICK_SECONDS)

    def on_line(self, service: Service, line: str) -> None:
        if service is not self.watcher:  # also true for the first moment of a new one; the next line counts
            return
        try:
            self.preflight = (time.monotonic(), json.loads(line))
        except ValueError:
            print(f"[preflight] {line}")

    def on_info(self, text: str) -> None:
        print(text, flush=True)
        self.notes = [*self.notes, f"{time.strftime('%H:%M:%S')} {text}"][-30:]

    def follow_profile(self, profile: str) -> None:
        """Watch the broker that this profile uses."""
        if profile == self.profile:
            return
        self.profile = profile
        old, self.watcher = self.watcher, self.start_watcher()
        self.preflight = (0.0, [])
        self.supervisor.stop([old])

    # --- Buttons ---

    def check_allowed(self, key: str, mock: list[str]) -> None:
        """Raise Refused if this would disturb something that is running."""
        group, name = key.split("/")
        running = self.running()
        others = [k for k in running if k.split("/")[0] not in (group, *OTHER_GROUPS)]
        if group not in OTHER_GROUPS and others:
            raise Refused(f"The {others[0].split('/')[0]} profile is running. Press Stop all first.")
        active = {k.split("/")[1] for k in running}
        excluded = set(self.spec(key).get("excludes", []))
        excluded |= {task for task, spec in self.config["tasks"].items() if name in spec.get("excludes", [])}
        if group == "robot" or group == "task":
            if clash := sorted(excluded & active):
                raise Refused(f"Stop {', '.join(clash)} first: both would control the robot.")
        if name == "mock":
            if not mock or set(mock) - set(SENSORS):
                raise Refused("Choose which sensors to fake.")
            real = [s for s in active if self.config["services"].get(s, {}).get("source") in mock]
            if real:
                raise Refused(f"Stop {', '.join(real)} first: the hub would mix real and fake values.")
        source = self.spec(key).get("source")
        if source and "mock" in active and source in self.services[f"{group}/mock"].command[-1].split(","):
            raise Refused(f"The mock generator is faking {source}. Stop it first.")

    def start(self, key: str, mock: list[str] = ()) -> None:
        """Start one service or task; returns at once."""
        group, name = key.split("/")
        with self.lock:
            if self.services[key].active:
                raise Refused(f"{name} is already running.")
            self.check_allowed(key, list(mock))
            service = self.build(group, name, list(mock))  # again, because .env may have changed
            self.services[key] = service
            if service.problems:
                raise Refused(f"{name}: {'; '.join(service.problems)}")
            if group not in OTHER_GROUPS:
                self.follow_profile(group)
            self.supervisor.start(service)

    def start_profile(self, profile: str) -> None:
        """Start what can run; the others show on the page what they are missing."""
        mock = self.config["profiles"][profile]["mock"]
        epoch, failed = self.epoch, []
        for name in self.config["profiles"][profile]["services"]:
            key = f"{profile}/{name}"
            if self.epoch != epoch:
                return
            if self.services[key].active:
                continue
            try:
                self.start(key, mock)
            except Refused as reason:
                failed.append(str(reason))
                if self.services[key].port:
                    break  # without the broker the others can only crash
            self.supervisor.wait_until_ready(self.services[key])
        if failed:
            raise Refused(" | ".join(dict.fromkeys(failed)))

    def stop(self, keys: list[str]) -> None:
        self.supervisor.stop([self.services[key] for key in keys])

    def restart(self, key: str) -> None:
        epoch, service = self.epoch, self.services[key]
        mock = service.command[-1].split(",") if key.endswith("/mock") else []
        self.supervisor.stop([service])
        if self.epoch == epoch:
            self.start(key, mock)

    def stop_all(self) -> None:
        self.epoch += 1
        self.stop(self.running())

    def act(self, request: dict) -> None:
        """One button press."""
        action, key, profile = request.get("action"), request.get("key"), request.get("profile")
        if action in ("start", "stop", "restart") and key not in self.services:
            raise Refused(f"Unknown service {key}")
        if action == "start":
            self.start(key, request.get("mock") or [])
        elif action == "stop":
            self.stop([key])
        elif action == "restart":
            self.restart(key)
        elif action == "start_profile" and profile in self.config["profiles"]:
            self.start_profile(profile)
        elif action == "stop_all":
            self.stop_all()
        else:
            raise Refused(f"Unknown action {action}")

    # --- What the page shows ---

    def describe(self, key: str, with_log: bool) -> dict:
        service, spec = self.services[key], self.spec(key)
        name = service.name
        return {
            "key": key, "name": name, "label": spec.get("label", name), "about": spec.get("about", ""),
            "state": service.state, "restarts": service.restarts,
            "problems": service.problems, "log": list(service.lines) if with_log else None,
        }

    def snapshot(self, open_logs: set[str]) -> dict:
        reported_at, lines = self.preflight
        fresh = time.monotonic() - reported_at < PREFLIGHT_MAX_AGE
        missing = "; ".join(self.watcher.problems) or "Waiting for the first report"
        groups = [*self.config["profiles"], *OTHER_GROUPS]
        return {
            "profile": self.profile,
            "sensors": SENSORS,
            "profiles": {p: spec["about"] for p, spec in self.config["profiles"].items()},
            "groups": {g: [self.describe(key, key in open_logs) for key in self.services if key.split("/")[0] == g]
                       for g in groups},
            "preflight": lines if fresh else [{"name": "preflight", "level": "warning", "text": missing}],
            "notes": self.notes,
        }


class Handler(BaseHTTPRequestHandler):
    dashboard: Dashboard
    protocol_version = "HTTP/1.1"

    def allowed(self) -> bool:
        """Only our own page. Any website open in this browser could send requests to 127.0.0.1 too, but it can't
        set a JSON content type without asking first, and a domain that points here has another Host."""
        port = self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return False
        return self.command == "GET" or self.headers.get("Content-Type") == "application/json"

    def reply(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def reply_json(self, code: int, data: dict) -> None:
        self.reply(code, json.dumps(data).encode(), "application/json")

    def do_GET(self) -> None:
        path, _, query = self.path.partition("?")
        if not self.allowed():
            self.reply_json(403, {"error": "forbidden"})
        elif path == "/":
            self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/state":
            self.reply_json(200, self.dashboard.snapshot(set(query.removeprefix("logs=").split(","))))
        else:
            self.reply_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if not self.allowed() or self.path != "/api/action":
            self.reply_json(403, {"error": "forbidden"})
            return
        try:
            self.dashboard.act(json.loads(body))
            self.reply_json(200, {})
        except Refused as reason:
            self.reply_json(409, {"error": str(reason)})
        except (ValueError, AttributeError) as error:
            self.reply_json(400, {"error": f"Bad request: {error}"})

    def log_message(self, *_: object) -> None:
        pass  # one line per poll would bury everything else


class Server(ThreadingHTTPServer):
    allow_reuse_address = not WINDOWS  # on Windows this would let a second dashboard share the port
    daemon_threads = True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    prepare_process()
    url = f"http://{HOST}:{args.port}"
    try:
        server = Server((HOST, args.port), Handler)
    except OSError:
        print(f"The dashboard is already running: {url}")
        if not args.no_browser:
            webbrowser.open(url)
        return
    dashboard = Handler.dashboard = Dashboard(load_config())
    print(f"Dashboard: {url}\nKeep this window open. Closing it stops everything; Ctrl+C stops it cleanly.", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopping...", flush=True)
        dashboard.stop_all()
        dashboard.supervisor.stop([dashboard.watcher])
        print("All stopped.", flush=True)


if __name__ == "__main__":
    main()
