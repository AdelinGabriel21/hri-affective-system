"""Start and stop all parts of the project with one command.

    python tools/launcher.py dev                      fake sensors and robot, everything on this laptop
    python tools/launcher.py robot                    NAO bridge, computer vision and EEG
    python tools/launcher.py robot --mock eeg         the same, with a fake EEG instead of the real one
    python tools/launcher.py robot --with polar       Polar reader on this laptop instead of the phone
    python tools/launcher.py robot --only nao,cv      (or --except eeg)
    python tools/launcher.py check [dev]              is everything sending? (preflight before a session)

Ctrl+C stops everything; a second Ctrl+C does not wait. Logs are in logs/<service>.log.
Services and profiles are defined in tools/services.toml. Needs Python 3.11+, no packages.
"""
import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

if sys.version_info < (3, 11):
    raise SystemExit("The launcher needs Python 3.11 or newer.")
import tomllib

ROOT = Path(__file__).resolve().parents[1]
CONFIG = Path(__file__).with_name("services.toml")
LOG_DIR = ROOT / "logs"
WINDOWS = os.name == "nt"

SENSORS = ("polar", "eeg", "cv")
RESTART_SECONDS = 3
MAX_RESTARTS = 3
STOP_SECONDS = 8     # time to say goodbye after Ctrl+C (robot sits down, armband stops streaming)
READY_SECONDS = 10

COLORS = {"gray": 90, "red": 91, "green": 92, "yellow": 93, "blue": 94, "magenta": 95, "cyan": 96}


# --- Output ---

class Console:
    """Prints whole lines from many threads, each with the colored name of its service."""

    def __init__(self, width: int):
        self.width = width
        self.lock = threading.Lock()
        self.colored = sys.stdout.isatty() and not os.getenv("NO_COLOR")
        if WINDOWS and self.colored:
            os.system("")  # switches on ANSI colors in the Windows console

    def line(self, name: str, color: str, text: str) -> None:
        prefix = f"{name:<{self.width}} |"
        if self.colored:
            prefix = f"\033[{COLORS.get(color, 97)}m{prefix}\033[0m"
        with self.lock:
            print(prefix, text, flush=True)

    def info(self, text: str) -> None:
        self.line("launcher", "white", text)


# --- Configuration ---

def read_env_file(path: Path) -> dict[str, str]:
    """KEY=VALUE lines, as python-dotenv reads them: quotes removed, # comments ignored."""
    values = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        key, separator, value = raw.strip().removeprefix("export ").partition("=")
        if not separator or key.startswith("#"):
            continue
        value = value.strip()
        if value[:1] in ("'", '"') and value.find(value[0], 1) > 0:
            value = value[1:value.find(value[0], 1)]
        else:
            value = value.split(" #")[0].strip()
        values[key.strip()] = value
    return values


def venv_python(venv: str) -> Path:
    return ROOT / venv / ("Scripts/python.exe" if WINDOWS else "bin/python")


def service_env(env_file: str | None, overrides: dict[str, str]) -> dict[str, str]:
    file_values = read_env_file(ROOT / env_file) if env_file and (ROOT / env_file).exists() else {}
    output = {"PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "WSL_UTF8": "1"}
    return {**file_values, **os.environ, **output, **{k: v.replace("{root}", str(ROOT)) for k, v in overrides.items()}}


@dataclass
class Service:
    name: str
    command: list[str]
    folder: Path
    env: dict[str, str]
    color: str
    port: int | None
    stop_command: list[str] | None
    restarts: int = 0
    process: subprocess.Popen | None = None
    restart_at: float | None = None
    threads: list[threading.Thread] = field(default_factory=list)


def build_service(name: str, spec: dict, profile_env: dict[str, str], mock: list[str]) -> tuple[Service, list[str]]:
    """The service and what is missing on this laptop before it can run."""
    problems = []
    program, *arguments = spec["command"]
    if "venv" in spec:
        executable = str(venv_python(spec["venv"]))
        if not Path(executable).exists():
            problems.append(f"no virtual environment in {spec['venv']} (run the setup in that folder)")
    else:
        search = os.pathsep.join([os.environ.get("PATH", ""), *spec.get("search", [])])
        executable = shutil.which(program, path=search) or program
        if not shutil.which(program, path=search):
            problems.append(f"{program} is not installed" + (f": {spec['setup']}" if "search" in spec else ""))
    missing = [path for path in spec.get("needs", []) if not (ROOT / path).exists()]
    if missing:
        problems.append(f"{', '.join(missing)} missing: {spec['setup']}")
    env_file = spec.get("env_file")
    # With profile_env the broker is already decided, so the service runs without its own .env
    if env_file and not profile_env and not (ROOT / env_file).exists() and (ROOT / f"{env_file}.example").exists():
        problems.append(f"{env_file} missing: copy {env_file}.example to it and fill it in")
    service = Service(
        name=name,
        command=[executable, *(a.replace("{mock}", ",".join(mock)) for a in arguments)],
        folder=ROOT / spec["folder"],
        env=service_env(env_file, profile_env),
        color=spec.get("color", "white"),
        port=spec.get("port"),
        stop_command=spec.get("stop"),
    )
    return service, problems


def choose_services(config: dict, profile: dict, args: argparse.Namespace) -> tuple[list[str], list[str]]:
    """Names of the services to start, and the sensors to fake."""
    specs = config["services"]
    mock = profile["mock"] if args.mock is None else args.mock
    if unknown := [m for m in mock if m not in SENSORS]:
        raise SystemExit(f"Can't mock {', '.join(unknown)}; choose from {', '.join(SENSORS)}")
    available = [*profile["services"], *profile.get("optional", []), *([] if "mock" in profile["services"] else ["mock"])]
    if unknown := [n for n in [*args.only, *args.skip, *args.extra] if n not in available]:
        raise SystemExit(f"Unknown service {', '.join(unknown)}; this profile has {', '.join(available)}")

    names = args.only or [*profile["services"], *(n for n in args.extra if n not in profile["services"])]
    if mock and not args.only and "mock" not in names:
        names.append("mock")
    if "mock" in names and not mock:
        raise SystemExit("Name the sensors to fake, for example: --mock eeg,cv")
    if "mock" in names:  # the hub would mix real and fake values of the same sensor
        names = [n for n in names if specs[n].get("source") not in mock]
    names = [n for n in names if n not in args.skip]
    if not names:
        raise SystemExit("Nothing left to start.")
    return names, mock


# --- Running ---

def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def kill_tree(process: subprocess.Popen) -> None:
    """The process and its children: a venv's python.exe on Windows only starts the real one."""
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    else:
        process.kill()


class Launcher:
    def __init__(self, services: list[Service], console: Console):
        self.services = services
        self.console = console
        self.interrupts = 0

    def run(self) -> int:
        """Until Ctrl+C or until nothing is left running."""
        # Ctrl+C in a console reaches every process started from it, so each service stops itself
        # the way it does when run by hand; the launcher only waits for them.
        signal.signal(signal.SIGINT, self.on_interrupt)
        LOG_DIR.mkdir(exist_ok=True)
        for service in self.services:
            (LOG_DIR / f"{service.name}.log").write_text("", encoding="utf-8")
            if not self.interrupts:
                self.start(service)
                self.wait_until_ready(service)
        self.console.info("Everything is started. Ctrl+C stops it.")
        while not self.interrupts and any(s.process or s.restart_at for s in self.services):
            for service in self.services:
                self.supervise(service)
            time.sleep(0.1)
        if self.interrupts:
            self.stop()
            return 0
        self.console.info("No service is running any more.")
        return 1

    def on_interrupt(self, *_: object) -> None:
        self.interrupts += 1

    def start(self, service: Service) -> None:
        service.restart_at = None
        if service.port and port_open(service.port):
            self.console.info(f"{service.name}: port {service.port} already answers, using that one")
            return
        # Ctrl+C must not reach what stop() ends in its own way: the broker, which has to outlive the
        # others, and services with a stop command
        own_group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
        try:
            service.process = subprocess.Popen(
                service.command, cwd=service.folder, env=service.env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                **(own_group if service.port or service.stop_command else {}),
            )
        except OSError as error:
            self.console.info(f"{service.name}: could not start ({error})")
            return
        reader = threading.Thread(target=self.copy_output, args=(service, service.process), daemon=True)
        reader.start()
        service.threads.append(reader)

    def copy_output(self, service: Service, process: subprocess.Popen) -> None:
        with open(LOG_DIR / f"{service.name}.log", "a", encoding="utf-8") as log:
            for line in process.stdout:
                line = line.rstrip()
                self.console.line(service.name, service.color, line)
                log.write(f"{time.strftime('%H:%M:%S')} {line}\n")
                log.flush()

    def wait_until_ready(self, service: Service) -> None:
        deadline = time.monotonic() + READY_SECONDS
        while service.port and service.process and not self.interrupts:
            if port_open(service.port) or service.process.poll() is not None:
                return
            if time.monotonic() > deadline:
                self.console.info(f"{service.name}: still not answering on port {service.port}, going on")
                return
            time.sleep(0.1)

    def supervise(self, service: Service) -> None:
        if service.restart_at and time.monotonic() >= service.restart_at:
            self.start(service)
        if service.process is None or service.process.poll() is None:
            return
        code, service.process = service.process.returncode, None
        # A moment for Ctrl+C to arrive here too, if that is what ended the service
        time.sleep(0.2)
        if self.interrupts:
            return
        if code == 0:
            self.console.info(f"{service.name}: finished")
        elif service.restarts < MAX_RESTARTS:
            service.restarts += 1
            service.restart_at = time.monotonic() + RESTART_SECONDS
            self.console.info(f"{service.name}: crashed (exit code {code}), restart {service.restarts}/{MAX_RESTARTS} "
                              f"in {RESTART_SECONDS} s")
        else:
            self.console.info(f"{service.name}: crashed again (exit code {code}), giving up. See logs/{service.name}.log")

    def stop(self) -> None:
        alive = [s for s in self.services if s.process and s.process.poll() is None]
        running = [s for s in alive if not s.port]
        self.console.info("Stopping...")
        for service in running:
            if service.stop_command:
                subprocess.Popen(service.stop_command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + STOP_SECONDS
        while running and time.monotonic() < deadline and self.interrupts < 2:
            time.sleep(0.1)
            running = [s for s in running if s.process.poll() is None]
        for service in running:
            self.console.info(f"{service.name}: did not stop by itself, ending it")
            kill_tree(service.process)
        for service in alive:
            if service.port:
                kill_tree(service.process)
        for service in self.services:
            for thread in service.threads:
                thread.join(timeout=1)
        self.console.info("All stopped.")


# --- Commands ---

def start_profile(config: dict, args: argparse.Namespace) -> int:
    profile = config["profiles"][args.command]
    names, mock = choose_services(config, profile, args)
    built = {name: build_service(name, config["services"][name], profile.get("env", {}), mock) for name in names}
    console = Console(max(len(n) for n in [*names, "launcher"]))
    problems = [(name, problem) for name, (_, found) in built.items() for problem in found]
    # A broker that is already running needs no installation
    problems = [(n, p) for n, p in problems if not (built[n][0].port and port_open(built[n][0].port))]
    if problems:
        for name, problem in problems:
            console.info(f"{name}: {problem}")
        console.info(f"Nothing was started. Fix this, or leave it out with --except {','.join(dict(problems))}")
        return 1
    console.info(f"{args.command}: {', '.join(names)}" + (f" | fake sensors: {', '.join(mock)}" if "mock" in names else ""))
    return Launcher([service for service, _ in built.values()], console).run()


def check(config: dict, args: argparse.Namespace) -> int:
    spec = config["check"]
    python = venv_python(spec["venv"])
    if not python.exists():
        raise SystemExit(f"No virtual environment in {spec['venv']}: run the setup in that folder first")
    env = service_env(spec["env_file"], config["profiles"][args.profile].get("env", {}))
    return subprocess.run([python, Path(__file__).with_name("broker_check.py")], env=env).returncode


def name_list(text: str) -> list[str]:
    return [name.strip() for name in text.split(",") if name.strip()]


def parse_args(config: dict) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, profile in config["profiles"].items():
        sub = commands.add_parser(name, help=profile["about"])
        sub.add_argument("--only", type=name_list, default=[], metavar="A,B", help="start only these services")
        sub.add_argument("--except", dest="skip", type=name_list, default=[], metavar="A,B", help="leave these out")
        sub.add_argument("--with", dest="extra", type=name_list, default=[], metavar="A,B",
                         help=f"also start these: {', '.join(profile.get('optional', [])) or 'none in this profile'}")
        sub.add_argument("--mock", type=name_list, metavar="A,B",
                         help=f"fake these sensors ({', '.join(SENSORS)}); their real readers are left out")
    sub = commands.add_parser("check", help="listen to the broker for 5 s and say what is running")
    sub.add_argument("profile", nargs="?", choices=list(config["profiles"]), default="robot",
                     help="dev checks the local broker (default: robot)")
    return parser.parse_args()


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    args = parse_args(config)
    return check(config, args) if args.command == "check" else start_profile(config, args)


if __name__ == "__main__":
    sys.exit(main())
