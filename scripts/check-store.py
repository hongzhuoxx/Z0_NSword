#!/usr/bin/env python3
"""Local reproduction of the Cardputer Zero store pre-upload and CI checks.

Sources:
  CardputerZero/dev-portal def779307f911ee4352392a387d74c47e2c66eab, site/debparse.js
  CardputerZero/packages 10db1c6962b8b9a8d0dec7e576e26dd92a581ca5,
    .github/scripts/install_path_policy.py and .github/workflows/process-web-submission.yml

Usage: python3 scripts/check-store.py package.deb [--strict]
"""
from __future__ import annotations

import argparse
import importlib.util
import io
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "netsword_store_path_policy", Path(__file__).resolve().parent / "store" / "install_path_policy.py")
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)

MAINTAINER_SCRIPTS = ("preinst", "postinst", "prerm", "postrm")
SCRIPT_PATTERNS = [
    ('rm\\s+(-\\w+\\s+)*(/|\\$\\{?HOME)', 'danger', 'maintainer 脚本包含对根目录/家目录的删除操作'),
    ('(curl|wget)[^\\n]*\\|\\s*(ba)?sh', 'danger', 'maintainer 脚本从网络下载并直接执行代码'),
    ('base64\\s+(-d|--decode)', 'warn', 'maintainer 脚本包含 base64 解码（可能隐藏内容）'),
    ('\\b(nc|ncat|netcat)\\b', 'warn', 'maintainer 脚本调用 netcat'),
    ('dd\\s+[^\\n]*of=/dev/', 'danger', 'maintainer 脚本直接写入设备文件'),
    ('mkfs|fdisk|parted', 'danger', 'maintainer 脚本包含磁盘分区/格式化命令'),
    ('/etc/(passwd|shadow|sudoers)', 'danger', 'maintainer 脚本操作系统认证文件'),
    ('chmod\\s+[0-7]*[4267][0-7]{2,}\\s', 'warn', 'maintainer 脚本修改敏感权限位'),
    ('crontab|/etc/cron', 'warn', 'maintainer 脚本安装计划任务'),
    ('systemctl\\s+(enable|start)', 'info', 'maintainer 脚本启用 systemd 服务（APPLaunch 应用常见）'),
]
CI_PATTERN = re.compile(r'''rm\s+(-[a-zA-Z]+\s+)*(/(\s|$)|/(bin|etc|usr|var|home|boot|lib))|(curl|wget)[^|]*\|\s*(ba)?sh|mkfs|/etc/(passwd|shadow|sudoers)|dd\s[^|]*of=/dev/''')
SERVICE_DIRS = ("lib/systemd/system/", "usr/lib/systemd/system/", "etc/systemd/system/")


def check_script(name: str, text: str) -> list[tuple[str, str]]:
    report = []
    for pattern, level, message in SCRIPT_PATTERNS:
        if re.search(pattern, text, re.ASCII):
            report.append((level, f"{message}（{name}）"))
    if any(CI_PATTERN.search(line) for line in text.splitlines()):
        report.append(("danger", f"CI: 维护者脚本中有危险模式（{name}）"))
    return report


def unit_runs_as_root(text: str) -> bool:
    in_service = False
    user = None
    dynamic = False
    for raw in text.split("\n"):
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("[") and line.endswith("]"):
            in_service = line.lower() == "[service]"
            continue
        if not in_service or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if key.lower() == "user":
            user = value
        elif key.lower() == "dynamicuser":
            dynamic = value.lower() in ("true", "yes", "1", "on")
    if dynamic:
        return False
    return user is None or user == "" or user in ("root", "0")


def read_deb(deb: Path):
    def entries(data):
        with tarfile.open(fileobj=io.BytesIO(data)) as tf:
            for m in tf.getmembers():
                path = re.sub(r"^\./", "", m.name).rstrip("/")
                content = tf.extractfile(m).read() if m.isfile() else b""
                yield path, m, content

    with tempfile.TemporaryDirectory() as td:
        target = Path(td) / "control"
        subprocess.run(["dpkg-deb", "-e", str(deb), str(target)], capture_output=True, check=True)
        controls = {}
        for name in ("control", *MAINTAINER_SCRIPTS):
            f = target / name
            if f.exists():
                controls[name] = f.read_text(encoding="utf-8", errors="replace")
    data_tar = subprocess.run(["dpkg-deb", "--fsys-tarfile", str(deb)], capture_output=True, check=True).stdout
    return controls, list(entries(data_tar))


def check_deb(deb: str | Path) -> list[tuple[str, str]]:
    controls, files = read_deb(Path(deb))
    control = {}
    for line in controls.get("control", "").splitlines():
        if ":" in line and not line.startswith((" ", "\t")):
            key, value = line.split(":", 1)
            control[key] = value.strip()

    report: list[tuple[str, str]] = []
    add = lambda level, message: report.append((level, message))
    for field in ("Package", "Version", "Architecture", "Maintainer"):
        if not control.get(field):
            add("danger", f"control 缺少 {field} 字段")
    pkg = control.get("Package", "")
    if pkg and not re.fullmatch(r"[a-z0-9][a-z0-9.+-]+", pkg):
        add("danger", f"包名不合法: {pkg}")
    if control.get("Architecture") and control["Architecture"] not in ("arm64", "all"):
        add("danger", f"架构必须是 arm64 或 all，当前: {control['Architecture']}")

    scripts = [name for name in MAINTAINER_SCRIPTS if name in controls]
    for name in scripts:
        report.extend(check_script(name, controls[name]))

    regular = {path: data for path, m, data in files if m.isfile()}
    desktop_path = next((p for p, m, _ in files if m.isfile() and
                         re.fullmatch(r"usr/share/APPLaunch/applications/[^/]+\.desktop", p)), None)
    if desktop_path:
        desktop = {}
        for line in regular[desktop_path].decode("utf-8", "replace").splitlines():
            line = line.strip()
            if line and not line.startswith(("[", "#")) and "=" in line:
                key, value = line.split("=", 1)
                desktop[key.strip()] = value.strip()
        add("pass", f".desktop: {desktop_path}")
        if not desktop.get("Name"):
            add("warn", ".desktop 缺少 Name")
        if not desktop.get("Exec"):
            add("danger", ".desktop 缺少 Exec")
        icon = desktop.get("Icon", "")
        if icon:
            rel = re.sub(r"^/", "", icon)
            found = next((regular[p] for p in (rel, "usr/share/APPLaunch/" + rel) if p in regular), None)
            if found is None:
                add("warn", f"桌面文件声明的图标不存在: {icon}")
            elif found[:8] == b"\x89PNG\r\n\x1a\n":
                add("pass", f"图标: {icon}")
            else:
                add("warn", f"图标不是 PNG: {icon}")
    else:
        add("danger", "缺少 usr/share/APPLaunch/applications/*.desktop")

    for path, m, data in files:
        if ".." in path:
            add("danger", f"路径穿越: {path}")
        if m.ischr() or m.isblk():
            add("danger", f"设备文件: {path}")
        if m.isfile():
            if m.mode & 0o4000:
                add("danger", f"setuid 可执行文件: {path}")
            if m.mode & 0o2000:
                add("warn", f"setgid 可执行文件: {path}")
            if m.mode & 0o002:
                add("warn", f"全局可写文件: {path}")
            if m.size > 50 * 1024 * 1024:
                add("warn", f"超大文件: {path}")
            if len(data) >= 20 and data[:4] == b"\x7fELF":
                if int.from_bytes(data[18:20], "little") != 183:
                    add("warn", f"非 arm64 的 ELF 二进制: {path}")
        if m.issym() and m.linkname.startswith("/") and not m.linkname.startswith("/usr/share/APPLaunch"):
            add("warn", f"符号链接指向包外绝对路径: {path} -> {m.linkname}")
        if not m.isdir() and pkg:
            issue = policy.install_path_issue(path, pkg)
            if not issue and m.isfile() and path.startswith(policy.UDEV_RULES_DIR):
                if policy.udev_rule_runs_programs(data.decode("utf-8", "replace")):
                    issue = policy.UDEV_EXEC_REASON
            if issue:
                add("danger", f"安装路径不合规: {path} —— {issue}")
        if m.isfile() and path.endswith(".service") and path.startswith(SERVICE_DIRS):
            if unit_runs_as_root(data.decode("utf-8", "replace")):
                add("danger", f"systemd 服务以 root 运行: {path}")
    if scripts:
        add("info", "包含 maintainer 脚本: " + ", ".join(scripts))
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="检查 deb 包是否符合 Cardputer Zero 商店规则")
    parser.add_argument("deb", nargs="+")
    parser.add_argument("--strict", action="store_true", help="警告也视为失败")
    args = parser.parse_args()
    failed = False
    symbols = {"danger": "✗", "warn": "⚠", "pass": "✓", "info": "i"}
    for deb in args.deb:
        try:
            report = check_deb(deb)
        except (OSError, ValueError, subprocess.SubprocessError, tarfile.TarError) as exc:
            print(f"✗ {deb}: {exc}", file=sys.stderr)
            failed = True
            continue
        print(f"商店预检: {deb}")
        for level, message in report:
            print(f"  {symbols[level]} {message}")
        bad_levels = {"danger", "warn"} if args.strict else {"danger"}
        if any(level in bad_levels for level, _ in report):
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
