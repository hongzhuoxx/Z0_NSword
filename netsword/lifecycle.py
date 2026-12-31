"""Process lifecycle management for the foreground NetSword application."""

from __future__ import annotations

import atexit
import ctypes
import os
import signal
import subprocess
import sys
import threading
import time
import traceback


class ShutdownRequested(BaseException):
    def __init__(self, signum: int):
        super().__init__(signum)
        self.signum = signum


def _prctl_parent_death(sig: int) -> None:
    if sys.platform.startswith("linux"):
        try:
            ctypes.CDLL(None, use_errno=True).prctl(1, int(sig), 0, 0, 0)
        except Exception:
            pass


def _group_exists(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


_GUARDIAN = r'''
import os, signal, sys
signal.signal(signal.SIGTERM, signal.SIG_IGN)
signal.signal(signal.SIGINT, signal.SIG_IGN)
signal.signal(signal.SIGHUP, signal.SIG_IGN)
groups = set()
with os.fdopen(int(sys.argv[1]), "r") as pipe:
    for line in pipe:
        try:
            op, value = line[0], int(line[1:])
        except ValueError:
            continue
        if op == "+":
            groups.add(value)
        elif op == "-":
            groups.discard(value)
for group in groups:
    try:
        os.killpg(group, signal.SIGKILL)
    except OSError:
        pass
'''


class Lifecycle:
    def __init__(self, hard_exit: bool = False):
        self.hard_exit = hard_exit
        self._lock = threading.RLock()
        self._children: dict[int, subprocess.Popen] = {}
        self._cleanup = None
        self._done = False
        self._closing = False
        self._signals = {}
        self._installed = False
        self._watchdog = None
        self.exit_code = 0
        self._guardian = None
        self._guardian_fd = None

    def _notify_guardian(self, op: str, pgid: int) -> None:
        if not self.hard_exit or os.name != "posix":
            return
        if self._guardian is None:
            read_fd, write_fd = os.pipe()
            try:
                self._guardian = self._original_popen(
                    [sys.executable, "-c", _GUARDIAN, str(read_fd)],
                    pass_fds=(read_fd,), close_fds=True, start_new_session=True,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except BaseException:
                os.close(write_fd)
                raise
            finally:
                os.close(read_fd)
            self._guardian_fd = write_fd
        try:
            os.write(self._guardian_fd, f"{op}{pgid}\n".encode("ascii"))
        except (BrokenPipeError, OSError):
            pass

    def _finish_guardian(self) -> None:
        fd, self._guardian_fd = self._guardian_fd, None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if self._guardian is not None:
            try:
                self._guardian.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self._guardian.kill()
                self._guardian.wait()

    def install(self) -> None:
        self._original_popen = subprocess.Popen
        self._original_thread_init = threading.Thread.__init__
        owner = self
        original_popen = self._original_popen
        original_init = self._original_thread_init

        class ManagedPopen(original_popen):
            def __init__(inner, *args, **kwargs):
                with owner._lock:
                    if owner._closing:
                        raise OSError("应用正在退出")
                    # Discard completed groups so the registry does not grow during scans.
                    for pgid, proc in list(owner._children.items()):
                        if proc.poll() is not None and not _group_exists(pgid):
                            del owner._children[pgid]
                            owner._notify_guardian("-", pgid)
                    if os.name == "posix":
                        kwargs["start_new_session"] = True
                        previous = kwargs.get("preexec_fn")
                        parent = os.getpid()

                        def child_setup():
                            if previous:
                                previous()
                            _prctl_parent_death(signal.SIGKILL)
                            if os.getppid() != parent:
                                os._exit(1)

                        kwargs["preexec_fn"] = child_setup
                    super().__init__(*args, **kwargs)
                    owner._children[inner.pid] = inner
                    owner._notify_guardian("+", inner.pid)

            def kill(inner):
                if os.name == "posix" and inner.pid in owner._children:
                    try:
                        os.killpg(inner.pid, signal.SIGKILL)
                        return
                    except ProcessLookupError:
                        return
                super().kill()

            def terminate(inner):
                if os.name == "posix" and inner.pid in owner._children:
                    try:
                        os.killpg(inner.pid, signal.SIGTERM)
                        return
                    except ProcessLookupError:
                        return
                super().terminate()

        def thread_init(thread, *args, **kwargs):
            original_init(thread, *args, **kwargs)
            thread.daemon = True

        # ThreadPoolExecutor workers are normally non-daemon and can delay process exit.
        threading.Thread.__init__ = thread_init
        subprocess.Popen = ManagedPopen
        self._installed = True
        atexit.register(self.shutdown)

        if threading.current_thread() is threading.main_thread():
            for name in ("SIGTERM", "SIGINT", "SIGHUP"):
                sig = getattr(signal, name, None)
                if sig is not None:
                    self._signals[sig] = signal.getsignal(sig)
                    signal.signal(sig, self._on_signal)

        if self.hard_exit:
            parent = os.getppid()
            _prctl_parent_death(signal.SIGTERM)
            if os.getppid() != parent:
                os.kill(os.getpid(), signal.SIGTERM)

    def set_cleanup(self, cleanup) -> None:
        self._cleanup = cleanup

    def _on_signal(self, signum, frame) -> None:
        if self._closing:
            return
        self.exit_code = 128 + signum
        raise ShutdownRequested(signum)

    def begin(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self.hard_exit:
            def force():
                self.kill_children()
                try:
                    sys.stderr.write("NetSword: forced exit after shutdown timeout\n")
                    sys.stderr.flush()
                except Exception:
                    pass
                os._exit(self.exit_code or 1)

            self._watchdog = threading.Timer(5.0, force)
            self._watchdog.daemon = True
            self._watchdog.start()

    def kill_children(self) -> None:
        with self._lock:
            children = list(self._children.items())
        for pgid, proc in children:
            try:
                if os.name == "posix":
                    os.killpg(pgid, signal.SIGTERM)
                elif proc.poll() is None:
                    proc.terminate()
            except ProcessLookupError:
                pass
            except OSError:
                pass

        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            alive = False
            for pgid, proc in children:
                proc.poll()
                if (os.name == "posix" and _group_exists(pgid)) or proc.poll() is None:
                    alive = True
            if not alive:
                break
            time.sleep(0.02)

        for pgid, proc in children:
            try:
                if os.name == "posix":
                    if _group_exists(pgid):
                        os.killpg(pgid, signal.SIGKILL)
                elif proc.poll() is None:
                    proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=0.5)
            except Exception:
                pass
            with self._lock:
                self._children.pop(pgid, None)
                if self._guardian_fd is not None and not self._closing:
                    self._notify_guardian("-", pgid)

    def shutdown(self) -> None:
        if self._done:
            return
        if getattr(self, "_in_shutdown", False):
            return
        self._in_shutdown = True
        try:
            self.begin()
            if self._cleanup:
                try:
                    self._cleanup()
                except BaseException:
                    traceback.print_exc()
            self.kill_children()

            deadline = time.monotonic() + 1.0
            for thread in threading.enumerate():
                if thread is threading.current_thread() or thread is threading.main_thread():
                    continue
                if thread is self._watchdog:
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    thread.join(remaining)
                except RuntimeError:
                    pass
            self.kill_children()
            self._finish_guardian()
        finally:
            self._done = True
            if self._watchdog and not self.hard_exit:
                self._watchdog.cancel()

    def restore(self) -> None:
        if self._installed:
            subprocess.Popen = self._original_popen
            threading.Thread.__init__ = self._original_thread_init
            self._installed = False
        atexit.unregister(self.shutdown)
        for sig, previous in self._signals.items():
            signal.signal(sig, previous)
        self._signals.clear()


def run_independent(actions) -> None:
    for name, action in actions:
        try:
            action()
        except BaseException:
            print(f"NetSword: cleanup failed for {name}", file=sys.stderr)
            traceback.print_exc()
