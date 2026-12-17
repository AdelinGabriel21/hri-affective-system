"""Start and stop all parts of the project with one command.

    python tools/launcher.py dev                      fake sensors and robot, everything on this laptop
    python tools/launcher.py robot                    NAO bridge, computer vision and EEG
    python tools/launcher.py robot --mock eeg         the same, with a fake EEG instead of the real one
    python tools/launcher.py robot --with polar       Polar reader on this laptop instead of the phone
    python tools/launcher.py robot --only nao,cv      (or --except eeg)
    python tools/launcher.py check [dev]              is everything sending? (preflight before a session)

Ctrl+C stops everything; a second Ctrl+C does not wait. Logs are in logs/<service>.log.
tools/dashboard.py does the same with buttons in the browser, on top of the Supervisor in this file.
Services and profiles are defined in tools/services.toml. Needs Python 3.11+, no packages.
"""
import argparse
import ctypes
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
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
LOG_LINES = 200      # kept in memory per service, for the dashboard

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
    """The interpreter of a virtual environment; some setup scripts call the folder .venv instead of venv."""
    interpreter = "Scripts/python.exe" if WINDOWS else "bin/python"
    folder = ROOT / venv
    found = [f / interpreter for f in (folder, folder.with_name(".venv")) if (f / interpreter).exists()]
    return found[0] if found else folder / interpreter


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
    color: str = "white"
    port: int | None = None
    stop_command: list[str] | None = None
    max_restarts: int = MAX_RESTARTS
    log_file: bool = True
    problems: list[str] = field(default_factory=list)  # what is missing on this laptop before it can run
    # stopped, running, external (someone else started it), restarting, stopping, finished, crashed
    state: str = "stopped"
    restarts: int = 0
    process: subprocess.Popen | None = None
    restart_at: float = 0.0
    lines: deque[str] = field(default_factory=lambda: deque(maxlen=LOG_LINES))
    reader: threading.Thread | None = None

    @property
    def active(self) -> bool:
        return self.state in ("running", "restarting", "stopping")


def build_service(name: str, spec: dict, profile_env: dict[str, str], mock: list[str] = ()) -> Service:
    problems = []
    program, *arguments = spec["command"]
    if "venv" in spec:
        executable = str(venv_python(spec["venv"]))
        if not Path(executable).exists():
            problems.append(f"no virtual environment {spec['venv']}: run the setup in that folder")
    else:
        search = os.pathsep.join([os.environ.get("PATH", ""), *spec.get("search", [])])
        executable = shutil.which(program, path=search) or program
        if not shutil.which(program, path=search):
            problems.append(f"{program} is not installed" + (f": {spec['setup']}" if "search" in spec else ""))
    missing = [path for path in spec.get("needs", []) if not (ROOT / path).exists()]
    if missing:
        problems.append(f"{', '.join(missing)} missing: {spec['setup']}")
    env_file = spec.get("env_file")
    env = service_env(env_file, profile_env)
    # With profile_env the broker is already decided, so the service runs without its own .env
    if env_file and not profile_env and not spec.get("env_optional") \
            and not (ROOT / env_file).exists() and (ROOT / f"{env_file}.example").exists():
        problems.append(f"{env_file} missing: copy {env_file}.example to it and fill it in")
    elif empty := [key for key in spec.get("required_env", []) if not env.get(key)]:
        problems.append(f"{', '.join(empty)} empty in {env_file}")
    port = spec.get("port")
    return Service(
        name=name,
        command=[executable, *(a.replace("{mock}", ",".join(mock)) for a in arguments)],
        folder=ROOT / spec["folder"],
        env=env,
        color=spec.get("color", "white"),
        port=port,
        stop_command=spec.get("stop"),
        problems=[] if port and port_open(port) else problems,  # already running: needs no installation
    )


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


class KillOnExit:
    """Windows job object: if the launcher dies in any way, also with its window, its services die too."""

    def __init__(self) -> None:
        if not WINDOWS:
            return
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel32.CreateJobObjectW.restype = ctypes.c_void_p
        self.job = ctypes.c_void_p(self.kernel32.CreateJobObjectW(None, None))
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION; only LimitFlags, after two 64-bit times, is set
        limits = (ctypes.c_byte * (144 if sys.maxsize > 2 ** 32 else 112))()
        kill_on_job_close, extended_limit_information = 0x2000, 9
        ctypes.c_uint32.from_buffer(limits, 16).value = kill_on_job_close
        self.kernel32.SetInformationJobObject(self.job, extended_limit_information, limits, ctypes.sizeof(limits))

    def add(self, process: subprocess.Popen) -> None:
        if WINDOWS:
            self.kernel32.AssignProcessToJobObject(self.job, ctypes.c_void_p(int(process._handle)))


# Windows can send Ctrl+C only to all processes of the sender's own console. So every service gets a console
# of its own (invisible), and this runs in a separate process that joins the service's console to press Ctrl+C.
PRESS_CTRL_C = """
import ctypes, sys
console = ctypes.windll.kernel32
console.FreeConsole()
if console.AttachConsole(int(sys.argv[1])):
    console.SetConsoleCtrlHandler(None, True)
    console.GenerateConsoleCtrlEvent(0, 0)
"""


def interrupt(service: Service) -> None:
    """Ask a service to stop the way Ctrl+C does when it is run by hand, so it can clean up."""
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if WINDOWS:
        quiet["creationflags"] = subprocess.CREATE_NO_WINDOW
    if service.stop_command:
        subprocess.Popen(service.stop_command, **quiet)
    elif WINDOWS:
        subprocess.Popen([sys.executable, "-c", PRESS_CTRL_C, str(service.process.pid)], **quiet)
    else:
        os.killpg(service.process.pid, signal.SIGINT)


def kill_tree(process: subprocess.Popen) -> None:
    """The process and its children: a venv's python.exe on Windows only starts the real one."""
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        os.killpg(process.pid, signal.SIGKILL)


class Supervisor:
    """Starts, restarts and stops services. Used by the command line below and by the dashboard.

    tick() has to be called a few times per second; the other methods may be called from any thread.
    """

    def __init__(self, show: Callable[[Service, str], None], info: Callable[[str], None]):
        self.show = show
        self.info = info
        self.lock = threading.RLock()
        self.job = KillOnExit()
        LOG_DIR.mkdir(exist_ok=True)

    def start(self, service: Service) -> None:
        """Start from scratch: a new log, and all restarts available again."""
        with self.lock:
            if service.active:
                return
            service.restarts = 0
            service.lines.clear()
            if service.log_file:
                (LOG_DIR / f"{service.name}.log").write_text("", encoding="utf-8")
            if service.port and port_open(service.port):
                service.state = "external"
                self.info(f"{service.name}: port {service.port} already answers, using that one")
                return
            self._launch(service)

    def _launch(self, service: Service) -> None:
        own_console = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {"start_new_session": True}
        try:
            service.process = subprocess.Popen(
                service.command, cwd=service.folder, env=service.env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                **own_console,
            )
        except OSError as error:
            service.state = "crashed"
            self.info(f"{service.name}: could not start ({error})")
            return
        self.job.add(service.process)
        service.state = "running"
        service.reader = threading.Thread(target=self._copy_output, args=(service, service.process), daemon=True)
        service.reader.start()

    def _copy_output(self, service: Service, process: subprocess.Popen) -> None:
        path = LOG_DIR / f"{service.name}.log" if service.log_file else os.devnull
        with open(path, "a", encoding="utf-8") as log:
            for line in process.stdout:
                line = line.rstrip()
                stamped = f"{time.strftime('%H:%M:%S')} {line}"
                service.lines.append(stamped)
                log.write(stamped + "\n")
                log.flush()
                self.show(service, line)

    def wait_until_ready(self, service: Service) -> None:
        """Until its port answers, so that the services started next can connect."""
        deadline = time.monotonic() + READY_SECONDS
        while service.port and service.state == "running" and service.process.poll() is None:
            if port_open(service.port):
                return
            if time.monotonic() > deadline:
                self.info(f"{service.name}: still not answering on port {service.port}, going on")
                return
            time.sleep(0.1)

    def tick(self, service: Service) -> None:
        """Notice that a service ended, and restart it when it is time to."""
        with self.lock:
            if service.state == "restarting" and time.monotonic() >= service.restart_at:
                self._launch(service)
            if service.state != "running" or service.process.poll() is None:
                return
            code = service.process.returncode
            if code == 0:
                service.state = "finished"
                self.info(f"{service.name}: finished")
            elif service.restarts < service.max_restarts:
                service.state = "restarting"
                service.restarts += 1
                service.restart_at = time.monotonic() + RESTART_SECONDS
                self.info(f"{service.name}: crashed (exit code {code}), restart {service.restarts}/"
                          f"{service.max_restarts} in {RESTART_SECONDS} s")
            else:
                service.state = "crashed"
                self.info(f"{service.name}: crashed (exit code {code}), giving up. See logs/{service.name}.log")

    def stop(self, services: list[Service], hurry: Callable[[], bool] = lambda: False) -> None:
        """Ask all of them to stop, wait up to STOP_SECONDS, end the rest. Services with a port go last,
        because the others need them to say goodbye (the robot's "offline" goes through the broker)."""
        self._stop_together([s for s in services if not s.port], hurry)
        self._stop_together([s for s in services if s.port], hurry)

    def _stop_together(self, services: list[Service], hurry: Callable[[], bool]) -> None:
        stopping = []
        with self.lock:
            for service in services:
                if service.state == "running":
                    service.state = "stopping"
                    interrupt(service)
                    stopping.append(service)
                elif service.state in ("restarting", "external"):
                    service.state = "stopped"
        deadline = time.monotonic() + STOP_SECONDS
        while any(s.process.poll() is None for s in stopping) and time.monotonic() < deadline and not hurry():
            time.sleep(0.1)
        for service in stopping:
            if service.process.poll() is None:
                self.info(f"{service.name}: did not stop by itself, ending it")
                kill_tree(service.process)
            service.reader.join(timeout=2)
            service.state = "stopped"


# --- Commands ---

def run_until_interrupted(services: list[Service], console: Console) -> int:
    """Until Ctrl+C or until nothing is left running."""
    interrupts = []
    signal.signal(signal.SIGINT, lambda *_: interrupts.append(1))
    supervisor = Supervisor(lambda service, line: console.line(service.name, service.color, line), console.info)
    for service in services:
        if not interrupts:
            supervisor.start(service)
            supervisor.wait_until_ready(service)
    console.info("Everything is started. Ctrl+C stops it.")
    while not interrupts and any(s.active for s in services):
        for service in services:
            supervisor.tick(service)
        time.sleep(0.1)
    if not interrupts:
        console.info("No service is running any more.")
        return 1
    console.info("Stopping...")
    supervisor.stop(services, hurry=lambda: len(interrupts) > 1)
    console.info("All stopped.")
    return 0


def start_profile(config: dict, args: argparse.Namespace) -> int:
    profile = config["profiles"][args.command]
    names, mock = choose_services(config, profile, args)
    services = [build_service(name, config["services"][name], profile.get("env", {}), mock) for name in names]
    console = Console(max(len(n) for n in [*names, "launcher"]))
    missing = [s for s in services if s.problems]
    for service in missing:
        for problem in service.problems:
            console.info(f"{service.name}: {problem}")
    if missing:
        console.info(f"Nothing was started. Fix this, or leave it out with --except {','.join(s.name for s in missing)}")
        return 1
    console.info(f"{args.command}: {', '.join(names)}" + (f" | fake sensors: {', '.join(mock)}" if "mock" in names else ""))
    return run_until_interrupted(services, console)


def preflight_service(config: dict, profile: str, *arguments: str) -> Service:
    """broker_check.py for the broker of this profile."""
    spec = config["profiles"][profile]
    service = build_service("preflight", config["tasks"]["preflight"], spec.get("env", {}))
    service.command += [*spec.get("preflight_args", []), *arguments]
    return service


def check(config: dict, args: argparse.Namespace) -> int:
    service = preflight_service(config, args.profile)
    if service.problems:
        raise SystemExit("\n".join(service.problems))
    return subprocess.run(service.command, cwd=service.folder, env=service.env).returncode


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


def load_config() -> dict:
    return tomllib.loads(CONFIG.read_text(encoding="utf-8"))


def prepare_process() -> None:
    """Settings that the services inherit, or that their output needs."""
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if WINDOWS:  # a parent may have switched Ctrl+C off, which every service would inherit
        ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)


def main() -> int:
    prepare_process()
    config = load_config()
    args = parse_args(config)
    return check(config, args) if args.command == "check" else start_profile(config, args)


if __name__ == "__main__":
    sys.exit(main())
