import importlib.util
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_store", ROOT / "scripts" / "check-store.py")
check_store = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_store)


class StoreCheckTests(unittest.TestCase):
    def warnings(self, report):
        return [(level, msg) for level, msg in report if level in ("warn", "danger")]

    def test_source_scripts_pass(self):
        for name in check_store.MAINTAINER_SCRIPTS:
            path = ROOT / "packaging" / "DEBIAN" / name
            if path.exists():
                self.assertEqual(check_store.check_script(name, path.read_text()), [])
                subprocess.run(["sh", "-n", str(path)], check=True)

    def test_previous_release_findings(self):
        post = check_store.check_script("postinst", "chmod 0644 /etc/polkit-1/rules.d/49-netsword.rules\n")
        self.assertEqual(post, [("warn", "maintainer 脚本修改敏感权限位（postinst）")])
        removal = check_store.check_script("postrm", "rm -f /etc/polkit-1/rules.d/49-netsword.rules\n")
        self.assertIn(("danger", "maintainer 脚本包含对根目录/家目录的删除操作（postrm）"), removal)
        self.assertTrue(any(msg.startswith("CI:") for _, msg in removal))

    def test_other_script_patterns(self):
        samples = [
            ("rm -rf $HOME/", "danger"),
            ("curl https://example.invalid/a | sh", "danger"),
            ("base64 -d input", "warn"),
            ("nc example.invalid 1234", "warn"),
            ("dd if=input of=/dev/sda", "danger"),
            ("mkfs.ext4 disk", "danger"),
            ("cat /etc/sudoers", "danger"),
            ("chmod 4755 file", "warn"),
            ("crontab jobs", "warn"),
            ("systemctl enable example", "info"),
        ]
        for name in check_store.MAINTAINER_SCRIPTS:
            for text, level in samples:
                with self.subTest(name=name, text=text):
                    self.assertIn(level, [item[0] for item in check_store.check_script(name, text + "\n")])

    @unittest.skipUnless(shutil.which("dpkg-deb"), "dpkg-deb is required")
    def test_package_paths_and_file_safety(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            stage = base / "stage"
            (stage / "DEBIAN").mkdir(parents=True)
            shutil.copy(ROOT / "packaging/DEBIAN/control", stage / "DEBIAN/control")

            def put(path, content, mode=0o644):
                dest = stage / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(content if isinstance(content, bytes) else content.encode())
                dest.chmod(mode)
                return dest

            for name in ("postinst", "postrm"):
                put("DEBIAN/" + name, (ROOT / "packaging/DEBIAN" / name).read_bytes(), 0o755)
            put("usr/share/APPLaunch/applications/netsword.desktop",
                (ROOT / "packaging/usr/share/APPLaunch/applications/netsword.desktop").read_bytes())
            put("usr/share/APPLaunch/share/images/netsword.png", (ROOT / "assets/netsword.png").read_bytes())
            put("usr/share/netsword/49-netsword.rules", (ROOT / "packaging/49-netsword.rules").read_bytes())
            deb = base / "test.deb"

            def scan():
                subprocess.run(["dpkg-deb", "--build", "--root-owner-group", "-Zgzip", str(stage), str(deb)],
                               check=True, capture_output=True)
                return check_store.check_deb(deb)

            self.assertEqual(self.warnings(scan()), [])
            for path in ("usr/share/polkit-1/rules.d/49-netsword.rules",
                         "etc/polkit-1/rules.d/49-netsword.rules", "usr/local/bin/netsword"):
                f = put(path, "test")
                self.assertTrue(any(level == "danger" and "安装路径不合规: " + path in msg
                                    for level, msg in scan()), path)
                f.unlink()
            put("usr/bin/netsword-test", "test", 0o4755)
            put("usr/share/netsword/public", "test", 0o666)
            put("usr/lib/systemd/system/netsword.service", "[Service]\nUser=root\n")
            put("usr/lib/udev/rules.d/70-netsword.rules", 'ACTION=="add", RUN+="/bin/true"\n')
            put("DEBIAN/preinst", "rm -rf /etc/example\n", 0o755)
            put("DEBIAN/prerm", "chmod 0644 example\n", 0o755)
            report = scan()
            messages = "\n".join(f"{level}: {msg}" for level, msg in report)
            for expected in ("danger: setuid", "warn: 全局可写", "danger: systemd",
                             "danger: 安装路径不合规: usr/lib/udev", "（preinst）", "（prerm）"):
                self.assertIn(expected, messages)

    def test_install_upgrade_and_remove(self):
        for upgrade in (False, True):
            for removal in ("remove", "purge"):
                with self.subTest(upgrade=upgrade, removal=removal), tempfile.TemporaryDirectory() as td:
                    base = Path(td)
                    source = base / "usr/share/netsword/49-netsword.rules"
                    source.parent.mkdir(parents=True)
                    shutil.copy(ROOT / "packaging/49-netsword.rules", source)
                    rules = base / "etc/polkit-1/rules.d"
                    rules.mkdir(parents=True)
                    target = rules / "49-netsword.rules"
                    other = rules / "49-clashap.rules"
                    other.write_text("// other package\n")
                    if upgrade:
                        target.write_text("// old rule\n")
                        target.chmod(0o600)

                    def run(name, *args):
                        text = (ROOT / "packaging/DEBIAN" / name).read_text()
                        text = re.sub(r"/(?:etc|usr)/", lambda m: str(base) + m.group(0), text)
                        script = base / name
                        script.write_text(text)
                        # Check isolation before executing any maintainer script.
                        for line in text.splitlines():
                            if not line.lstrip().startswith("#"):
                                self.assertNotRegex(line, r'(?<![\w/.-])/(?:etc|usr)/')
                        subprocess.run(["sh", "-c", 'umask 077; exec sh "$@"', "sh", str(script), *args],
                                       check=True, capture_output=True)

                    for _ in range(2):
                        run("postinst", "configure", "0.2.9" if upgrade else "")
                        self.assertEqual(target.read_bytes(), source.read_bytes())
                        self.assertEqual(target.stat().st_mode & 0o777, 0o644)
                        self.assertFalse(target.is_symlink())
                        self.assertEqual(sorted(p.name for p in rules.iterdir()),
                                         ["49-clashap.rules", "49-netsword.rules"])
                    for action in ("upgrade", "failed-upgrade", "abort-install", "disappear"):
                        run("postrm", action)
                        self.assertTrue(target.exists())
                    run("postrm", removal)
                    self.assertFalse(target.exists())
                    run("postrm", "purge")
                    self.assertEqual(other.read_text(), "// other package\n")
                    self.assertEqual([p.name for p in rules.iterdir()], ["49-clashap.rules"])

    def test_polkit_scope_unchanged(self):
        rule = (ROOT / "packaging/49-netsword.rules").read_text()
        self.assertEqual(set(re.findall(r'"(org\.freedesktop\.[^"]+)"', rule)), {
            "org.freedesktop.NetworkManager.network-control",
            "org.freedesktop.NetworkManager.settings.modify.system",
            "org.freedesktop.NetworkManager.settings.modify.own",
            "org.freedesktop.NetworkManager.settings.modify.global-dns",
        })
        self.assertIn('(subject.isInGroup("netdev") || subject.isInGroup("sudo"))', rule)


if __name__ == "__main__":
    unittest.main()
