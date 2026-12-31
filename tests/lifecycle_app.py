"""Helper process used by lifecycle integration tests."""
import json
import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from netsword import ui as ui_module

mode, directory = sys.argv[1], sys.argv[2]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FB:
    def __init__(self, *args):
        pass

    def blit_pil(self, image):
        pass

    def close(self):
        pass


class KB:
    def __init__(self, *args, **kwargs):
        self.ready = False

    def esc_hold_progress(self):
        return 0

    def close(self):
        pass

    def read_event(self, timeout=0, text_mode=False):
        if os.path.exists(os.path.join(directory, "exit")):
            if mode == "long_esc":
                return ("KEY", "ESC_LONG")
            if mode in ("ctrl_q", "cleanup_error"):
                return ("KEY", "QUIT")
            if mode == "crash":
                raise RuntimeError("simulated crash")
        time.sleep(.03)
        return None


original = ui_module.NetSwordUI


class TestUI(original):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def run(self, lifecycle=None):
        # Start services through a wrapper when the framebuffer/keyboard are initialized.
        return start(self, lifecycle)


def start(u, lifecycle):
    ports = []
    while len(ports) < 3:
        p = free_port()
        if p not in ports and p != 8089 and p != u.web_port:
            ports.append(p)
    tcp, udp, http = ports
    assert u.tcp_mgr.tcp_listen(tcp)[0]
    assert u.tcp_mgr.udp_listen(udp)[0]
    assert u.http_wb.server.start(http)[0]
    client = socket.create_connection(("127.0.0.1", tcp))
    for _ in range(100):
        if u.tcp_mgr.status()["tcp_server_peers"]:
            break
        time.sleep(.01)
    u.tcp_mgr.tcp_connect("127.0.0.1", http)

    master, slave = os.openpty()
    slave_name = os.ttyname(slave)
    os.close(slave)
    ok, msg = u.serial_mgr.open(slave_name, 9600)
    assert ok, msg
    u.mb_polling = True
    u.s7_polling = True

    child = subprocess.Popen(
        ["sh", "-c", "trap '' TERM; sleep 300 & echo ready; wait"],
        stdout=subprocess.PIPE, text=True,
    )
    child.stdout.readline()

    def runner():
        subprocess.run(["sleep", "300"])

    import threading
    t = threading.Thread(target=runner)
    t.start()
    assert t.daemon
    pool = ThreadPoolExecutor(max_workers=1)
    pool.submit(time.sleep, .1)

    original_run = original.run

    # Write readiness only after the web server has actually started.
    def announce():
        while not u.web_srv.running:
            time.sleep(.01)
        data = {"tcp": [tcp, http, u.web_port], "udp": [udp],
                "children": list(lifecycle._children), "group": child.pid}
        tmp = os.path.join(directory, "ready.tmp")
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, os.path.join(directory, "ready.json"))

    threading.Thread(target=announce, daemon=True).start()
    if mode == "cleanup_error":
        def fail():
            raise RuntimeError("cleanup error")
        u.serial_mgr.close = fail
    original_run(u, lifecycle=lifecycle)
    client.close()
    os.close(master)


ui_module.NetSwordUI = TestUI
ui_module.Framebuffer = FB
ui_module.KeyboardInput = KB
sys.argv = ["netsword-ui", "--web-port", str(free_port())]
ui_module.main()
