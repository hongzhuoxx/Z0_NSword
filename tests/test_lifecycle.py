import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def alive(pid):
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        return state != "Z"
    except (FileNotFoundError, ProcessLookupError):
        return False


def group_members(pgid):
    result = []
    for p in Path("/proc").iterdir():
        if p.name.isdigit():
            try:
                fields = (p / "stat").read_text().rsplit(")", 1)[1].split()
                if int(fields[2]) == pgid and fields[0] != "Z":
                    result.append(int(p.name))
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                pass
    return result


class LifecycleTests(unittest.TestCase):
    def exercise(self, mode):
        with tempfile.TemporaryDirectory(prefix="netsword-life-") as d:
            env = dict(os.environ, XDG_DATA_HOME=d, PYTHONPATH=str(ROOT), HOME=d)
            log = open(os.path.join(d, "log"), "w+")
            proc = subprocess.Popen(
                [sys.executable, str(ROOT / "tests/lifecycle_app.py"), mode, d],
                cwd=ROOT, env=env, stdout=log, stderr=log,
            )
            data = None
            try:
                deadline = time.monotonic() + 15
                ready = Path(d) / "ready.json"
                while time.monotonic() < deadline and not ready.exists() and proc.poll() is None:
                    time.sleep(.05)
                if not ready.exists():
                    log.seek(0)
                    self.fail("Application did not start: " + log.read())
                data = json.loads(ready.read_text())
                for port in data["tcp"]:
                    with socket.create_connection(("127.0.0.1", port), timeout=1):
                        pass
                self.assertTrue(group_members(data["group"]))

                signals = {"term": signal.SIGTERM, "int": signal.SIGINT, "hup": signal.SIGHUP}
                if mode in signals:
                    proc.send_signal(signals[mode])
                elif mode == "kill":
                    proc.kill()
                else:
                    (Path(d) / "exit").touch()
                code = proc.wait(timeout=8)
                log.seek(0)
                output = log.read()
                if mode in signals:
                    self.assertEqual(code, 128 + signals[mode], output)
                elif mode in ("crash", "kill"):
                    self.assertNotEqual(code, 0, output)
                else:
                    self.assertEqual(code, 0, output)

                for port in data["tcp"]:
                    for family, host in ((socket.AF_INET, "0.0.0.0"),):
                        with socket.socket(family, socket.SOCK_STREAM) as s:
                            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                            s.bind((host, port))
                for port in data["udp"]:
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                        s.bind(("0.0.0.0", port))

                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    remaining = [pid for pid in data["children"] if alive(pid)]
                    remaining += group_members(data["group"])
                    if not remaining:
                        break
                    time.sleep(.05)
                self.assertEqual(remaining, [], output)
                if mode == "crash":
                    self.assertIn("simulated crash", (Path(d) / "netsword/crash.log").read_text())
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                if data:
                    for pid in data["children"]:
                        try:
                            os.killpg(pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                log.close()

    def test_long_escape_stops_everything(self):
        self.exercise("long_esc")

    def test_ctrl_q_stops_everything(self):
        self.exercise("ctrl_q")

    def test_sigterm_stops_everything(self):
        self.exercise("term")

    def test_sigint_stops_everything(self):
        self.exercise("int")

    def test_sighup_stops_everything(self):
        self.exercise("hup")

    def test_crash_stops_everything(self):
        self.exercise("crash")

    def test_one_cleanup_error_does_not_skip_other_services(self):
        self.exercise("cleanup_error")

    def test_children_stop_if_parent_is_killed(self):
        self.exercise("kill")

    def test_launcher_runs_app_in_foreground(self):
        desktop = (ROOT / "packaging/usr/share/APPLaunch/applications/netsword.desktop").read_text()
        launcher = (ROOT / "packaging/usr/share/APPLaunch/bin/NetSword").read_text()
        self.assertIn("Exec=/usr/share/APPLaunch/bin/NetSword", desktop)
        self.assertIn('exec /usr/bin/netsword-ui "$@"', launcher)
        self.assertNotIn("nohup", launcher)
        self.assertNotIn("setsid", launcher)
        self.assertFalse(any(line.rstrip().endswith("&") for line in (desktop + launcher).splitlines()))


if __name__ == "__main__":
    unittest.main()
