#!/usr/bin/env python3
"""MuMu (macOS) ADB 连接工具 —— 从 uc_mumu_deploy 的编排脚本提炼的可复用实现。

核心链路：
    mumutool info all  ->  找到实例的 adb_port（仅 running 实例才有）
    adb connect 127.0.0.1:<adb_port>
    adb -s 127.0.0.1:<adb_port> shell getprop sys.boot_completed   # 等 == 1

不依赖 PATH 里的 adb（本机没有），直接用 MuMu 自带的那一份。

用法示例：
    python3 mumu_adb.py list
    python3 mumu_adb.py doctor
    python3 mumu_adb.py connect 2            # 按 index
    python3 mumu_adb.py connect "我的安卓(1)"  # 按显示名
    python3 mumu_adb.py open 3               # 开机并等就绪
    python3 mumu_adb.py shell 2 -- getprop ro.build.version.sdk
    python3 mumu_adb.py tap 2 540 960
    python3 mumu_adb.py ui 2
    python3 mumu_adb.py shot 2 /tmp/mumu.png
    python3 mumu_adb.py forward 2 9096 9096
    python3 mumu_adb.py restart-adb
"""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time

MUMU_CANDIDATES = [
    os.environ.get("MUMU_TOOL", ""),
    "/Applications/MuMuPlayer.app/Contents/MacOS/mumutool",
    "/Applications/MuMuPlayer.app/Contents/MacOS/mumu-cli",
]
ADB_CANDIDATES = [
    os.environ.get("MUMU_ADB", ""),
    "/Applications/MuMuPlayer.app/Contents/MacOS/MuMuEmulator.app/Contents/MacOS/tools/adb",
    "/Applications/MuMuPlayer.app/Contents/MacOS/tools/adb",
    "/Applications/MuMuPlayer.app/Contents/MacOS/MuMuEmulator.app/Contents/MacOS/adb",
]

BOOT_TIMEOUT = 180
POLL = 2.0
ADB_RESTART_GAP = 30.0
HANG_BEFORE_RESTART = 3
_LAST_RESTART = [0.0]


class ToolError(RuntimeError):
    pass


# ------------------------------------------------------------------
# 工具定位
# ------------------------------------------------------------------

def _first_exec(paths):
    for p in paths:
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def find_mumu():
    p = _first_exec(MUMU_CANDIDATES)
    if not p:
        raise ToolError("找不到 mumutool。装 MuMu 模拟器，或设 MUMU_TOOL=/path/to/mumutool")
    return p


def find_adb():
    p = _first_exec(ADB_CANDIDATES)
    if p:
        return p
    p = shutil.which("adb")
    if p:
        return p
    # 兜底：在 MuMu.app 里搜 adb（不同版本目录会变）
    for root, _dirs, files in os.walk("/Applications/MuMuPlayer.app"):
        if "adb" in files:
            cand = os.path.join(root, "adb")
            if os.access(cand, os.X_OK):
                return cand
    raise ToolError("找不到 adb。设 MUMU_ADB=/path/to/adb（MuMu 自带 tools/adb）")


MUMU = None
ADB = None


def tools():
    global MUMU, ADB
    if MUMU is None:
        MUMU = find_mumu()
    if ADB is None:
        ADB = find_adb()
    return MUMU, ADB


def log(msg):
    print(msg, file=sys.stderr, flush=True)


# ------------------------------------------------------------------
# 进程封装：macOS 没有 timeout(1)，一律用 subprocess 超时
# ------------------------------------------------------------------

class Result(object):
    def __init__(self, cmd, rc, out, err, hung=False):
        self.cmd = cmd
        self.returncode = rc
        self.stdout = out
        self.stderr = err
        self.hung = hung


def run(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return Result(cmd, p.returncode, p.stdout, p.stderr)
    except subprocess.TimeoutExpired as e:
        out = e.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        log("超时 %ss: %s" % (timeout, " ".join(stringify(cmd))))
        return Result(cmd, -9, out or "", "TimeoutExpired", hung=True)


def stringify(cmd):
    return [str(x) for x in cmd]


def mumu_json(*args, timeout=30):
    m, _ = tools()
    r = run([m] + stringify(args), timeout=timeout)
    raw = (r.stdout or "").strip()
    data = {}
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            data = {}
    err = r.stderr or ""
    if "invalidPort" in err or "invalidPort" in raw:
        # 主程序没起来，拉一次再试
        log("mumutool 报 invalidPort，尝试拉起 MuMuPlayer")
        subprocess.Popen(["open", "-a", "MuMuPlayer"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(4)
        r = run([m] + stringify(args), timeout=timeout)
        raw = (r.stdout or "").strip()
        try:
            data = json.loads(raw)
        except ValueError:
            data = {}
    return data, r


def adb(*args, serial=None, timeout=30, check=True):
    _, a = tools()
    cmd = [a] + (["-s", serial] if serial else []) + stringify(args)
    r = run(cmd, timeout=timeout)
    if check:
        if r.hung:
            raise ToolError("adb 超时: %s" % " ".join(cmd[1:]))
        if r.returncode != 0:
            raise ToolError("adb 失败(%d): %s\n%s%s" % (
                r.returncode, " ".join(cmd[1:]),
                (r.stdout or "").strip(), (r.stderr or "").strip()))
    return r


# ------------------------------------------------------------------
# 实例信息
# ------------------------------------------------------------------

def info_all():
    data, r = mumu_json("info", "all", timeout=30)
    if not isinstance(data, dict) or data.get("errcode") not in (0, None):
        raise ToolError("mumutool info all 失败：%s%s" % (
            (r.stdout or "").strip()[:300], (r.stderr or "").strip()[:300]))
    results = ((data.get("return") or {}).get("results")) or []
    out = {}
    for item in results:
        try:
            out[int(item.get("index"))] = item
        except (TypeError, ValueError):
            continue
    return out


def server_port():
    data, _ = mumu_json("port", timeout=20)
    return (data or {}).get("server-port")


def resolve(ref):
    """把 index / 显示名 / adb_port / serial 解析成 (index, info, serial_or_None)。"""
    s = str(ref).strip()
    inst = info_all()

    if ":" in s or s.startswith("emulator-"):
        return None, {}, s

    if s.isdigit():
        idx = int(s)
        if idx in inst:
            return idx, inst[idx], None
        # 也接受直接给 adb_port
        for i, item in inst.items():
            if int(item.get("adb_port") or 0) == idx:
                return i, item, None
        raise ToolError("找不到 index/adb_port = %s（先跑 list）" % s)

    matches = [i for i, item in inst.items() if str(item.get("name", "")).strip() == s]
    if not matches:
        fuzzy = [i for i, item in inst.items() if s in str(item.get("name", ""))]
        if len(fuzzy) == 1:
            matches = fuzzy
        elif len(fuzzy) > 1:
            raise ToolError("名字 '%s' 匹配多个实例：%s" % (s, fuzzy))
    if not matches:
        raise ToolError("找不到名为 '%s' 的实例" % s)
    idx = sorted(matches)[-1]
    return idx, inst[idx], None


def serial_for(ref, open_if_needed=True, boot_timeout=BOOT_TIMEOUT):
    idx, item, direct = resolve(ref)
    if direct:
        return direct
    state = item.get("state")
    port = item.get("adb_port")
    if state != "running" or not port:
        if not open_if_needed:
            raise ToolError("实例 index=%s state=%s 未运行，先 open" % (idx, state))
        idx = ensure_running(idx)
        item = info_all().get(idx) or {}
        port = item.get("adb_port")
    if not port:
        raise ToolError("实例 index=%s 没有 adb_port（可能还在开机）" % idx)
    return wait_boot(int(port), index=idx, timeout=boot_timeout)


def ensure_running(index):
    """mumutool open 并等到 state=running + enableScreen=true，返回 index。"""
    m, _ = tools()
    item = info_all().get(index) or {}
    if item.get("state") == "running" and (item.get("state_detail") or {}).get("enableScreen"):
        return index
    log("开机 index=%s ..." % index)
    r = run([m, "open", str(index)], timeout=60)
    if r.returncode != 0:
        raise ToolError("open 失败 index=%s: %s" % (index, (r.stderr or r.stdout).strip()[:300]))
    deadline = time.time() + 120
    while time.time() < deadline:
        cur = info_all().get(index) or {}
        if cur.get("state") == "running" and (cur.get("state_detail") or {}).get("enableScreen"):
            log("就绪 index=%s adb_port=%s" % (index, cur.get("adb_port")))
            return index
        time.sleep(POLL)
    raise ToolError("等实例 index=%s 就绪超时" % index)


def tcp_open(host, port, timeout=1.0):
    try:
        s = socket.create_connection((host, int(port)), timeout=timeout)
        s.close()
        return True
    except Exception:
        return False


def adb_server_ok():
    r = run([tools()[1], "devices"], timeout=8)
    return not r.hung


def restart_adb(serial=None, force=False):
    now = time.time()
    if not force and now - _LAST_RESTART[0] < ADB_RESTART_GAP:
        log("刚重启过 adb，跳过")
        return False
    _LAST_RESTART[0] = now
    _, a = tools()
    log("kill-server / start-server")
    run([a, "kill-server"], timeout=8)
    time.sleep(1.0)
    run([a, "start-server"], timeout=15)
    time.sleep(1.5)
    if serial:
        adb("disconnect", serial, check=False, timeout=8)
        r = adb("connect", serial, check=False, timeout=12)
        log("重连 %s -> %s" % (serial, (r.stdout or r.stderr).strip()[:160]))
    return True


def wait_boot(port, index=None, timeout=BOOT_TIMEOUT):
    """等 127.0.0.1:port 可连 + sys.boot_completed==1，返回 serial。

    开机阶段 getprop 慢是正常的，只重试；只有 `adb devices` 自己也卡住才重启 server。
    """
    port = int(port)
    serial = "127.0.0.1:%d" % port
    deadline = time.time() + timeout
    streak = 0
    last_note = 0.0
    while time.time() < deadline:
        if index is not None:
            fresh = (info_all().get(index) or {}).get("adb_port")
            if fresh and int(fresh) != port:
                log("adb_port 变化 %s -> %s" % (port, fresh))
                port, serial = int(fresh), "127.0.0.1:%d" % int(fresh)

        if not tcp_open("127.0.0.1", port):
            now = time.time()
            if now - last_note > 8:
                log("等端口 127.0.0.1:%s 监听" % port)
                last_note = now
            streak = 0
            time.sleep(POLL)
            continue

        r = adb("connect", serial, check=False, timeout=8)
        out = ((r.stdout or "") + (r.stderr or "")).lower()
        if r.hung:
            streak += 1
            if streak >= HANG_BEFORE_RESTART and not adb_server_ok():
                restart_adb()
                streak = 0
            time.sleep(POLL)
            continue
        if "failed" in out or "refused" in out or "cannot connect" in out:
            streak = 0
            time.sleep(POLL)
            continue

        res = adb("shell", "getprop", "sys.boot_completed",
                  serial=serial, check=False, timeout=12)
        val = ((res.stdout or "").strip().splitlines() or [""])[-1].strip()
        if val == "1":
            log("启动完成 %s" % serial)
            return serial
        if res.hung:
            streak += 1
            if adb_server_ok():
                streak = 0
            elif streak >= HANG_BEFORE_RESTART:
                restart_adb(serial=serial)
                streak = 0
            time.sleep(POLL)
            continue
        streak = 0
        if "offline" in (((res.stdout or "") + (res.stderr or "")).lower()):
            adb("disconnect", serial, check=False, timeout=8)
        time.sleep(POLL)
    raise ToolError("等 Android 启动完成超时（%ss）：%s" % (timeout, serial))


# ------------------------------------------------------------------
# 子命令
# ------------------------------------------------------------------

def cmd_list(args):
    inst = info_all()
    rows = []
    for idx in sorted(inst):
        item = inst[idx]
        port = item.get("adb_port")
        alive = bool(port) and tcp_open("127.0.0.1", port, 0.3)
        rows.append({
            "index": idx,
            "name": item.get("name"),
            "state": item.get("state"),
            "adb_port": port,
            "port_open": alive,
            "serial": ("127.0.0.1:%s" % port) if port else None,
            "pid": item.get("pid"),
        })
    if args.json:
        print(json.dumps({"server_port": server_port(), "instances": rows},
                         ensure_ascii=False, indent=2))
        return 0
    print("MuMu 控制端口: %s    mumutool: %s" % (server_port(), tools()[0]))
    print("%-6s %-8s %-10s %-10s %-6s %s" % ("IDX", "STATE", "ADB_PORT", "PORT", "PID", "NAME"))
    for r in rows:
        print("%-6s %-8s %-10s %-10s %-6s %s" % (
            r["index"], r["state"], r["adb_port"] or "-",
            "open" if r["port_open"] else "-", r["pid"] or "-", r["name"]))
    return 0


def cmd_doctor(args):
    _, a = tools()
    print("mumutool : %s" % tools()[0])
    print("adb      : %s" % a)
    print("PATH adb : %s" % (shutil.which("adb") or "(无，正常)"))
    print("server   : %s" % server_port())
    r = run([a, "version"], timeout=10)
    print("adb ver  : %s" % ((r.stdout or r.stderr).strip().splitlines()[0] if (r.stdout or r.stderr).strip() else "?"))
    r = run([a, "devices", "-l"], timeout=10)
    print("devices  :")
    print((r.stdout or r.stderr).rstrip() or "(空)")
    inst = info_all()
    running = [(i, x) for i, x in inst.items() if x.get("state") == "running"]
    print("running  : %s" % (", ".join("%s=%s:%s" % (i, x.get("name"), x.get("adb_port"))
                                       for i, x in running) or "(无)"))
    for i, x in running:
        port = x.get("adb_port")
        if not port:
            print("  [warn] index=%s running 但无 adb_port" % i)
            continue
        s = adb("shell", "getprop", "sys.boot_completed",
                serial="127.0.0.1:%s" % port, check=False, timeout=10)
        print("  index=%s tcp=%s boot_completed=%s" % (
            i, tcp_open("127.0.0.1", port), (s.stdout or "").strip() or "(超时)"))
    return 0


def cmd_connect(args):
    idx, item, direct = resolve(args.ref)
    if direct:
        s = direct
    else:
        s = serial_for(args.ref, open_if_needed=not args.no_open, boot_timeout=args.timeout)
    if not args.quiet:
        print("serial=%s" % s, file=sys.stderr)
        r = adb("shell", "getprop", "ro.product.model", serial=s, check=False, timeout=10)
        print("model=%s" % (r.stdout or "").strip(), file=sys.stderr)
        r = adb("shell", "wm", "size", serial=s, check=False, timeout=10)
        print("screen=%s" % (r.stdout or "").strip().replace("Physical size: ", ""), file=sys.stderr)
    print(s)
    return 0


def cmd_open(args):
    idx, item, _ = resolve(args.ref)
    if idx is None:
        raise ToolError("open 需要 index 或名字，不是 serial")
    ensure_running(idx)
    s = serial_for(idx, open_if_needed=True, boot_timeout=args.timeout)
    print(s)
    return 0


def cmd_close(args):
    m, _ = tools()
    idx, item, _ = resolve(args.ref)
    if idx is None:
        raise ToolError("close 需要 index 或名字")
    r = run([m, "close", str(idx)], timeout=60)
    print((r.stdout or "").strip() or "closed index=%s" % idx)
    return 0 if r.returncode == 0 else 1


def _serial(args):
    if getattr(args, "serial", None):
        return args.serial
    return serial_for(args.ref, open_if_needed=True)


def cmd_shell(args):
    s = _serial(args)
    cmd = args.cmd
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    r = adb("shell", *cmd, serial=s, check=False, timeout=args.timeout)
    sys.stdout.write(r.stdout or "")
    sys.stderr.write(r.stderr or "")
    return r.returncode if r.returncode not in (-9,) else 1


def cmd_devices(args):
    r = adb("devices", "-l", timeout=10)
    print((r.stdout or "").rstrip())
    return 0


def cmd_tap(args):
    adb("shell", "input", "tap", str(int(args.x)), str(int(args.y)),
        serial=_serial(args), timeout=15)
    return 0


def cmd_swipe(args):
    adb("shell", "input", "swipe", str(args.x1), str(args.y1), str(args.x2), str(args.y2),
        str(args.duration), serial=_serial(args), timeout=20)
    return 0


def cmd_key(args):
    adb("shell", "input", "keyevent", str(args.keycode), serial=_serial(args), timeout=15)
    return 0


def cmd_text(args):
    txt = args.text.replace(" ", "%s")
    adb("shell", "input", "text", txt, serial=_serial(args), timeout=15)
    return 0


def cmd_ui(args):
    s = _serial(args)
    adb("shell", "uiautomator", "dump", "/sdcard/uidump.xml", serial=s, check=False, timeout=20)
    r = adb("shell", "cat", "/sdcard/uidump.xml", serial=s, check=False, timeout=15)
    print(r.stdout or "")
    return 0


def cmd_shot(args):
    s = _serial(args)
    adb("shell", "screencap", "-p", "/sdcard/mumu_shot.png", serial=s, timeout=20)
    r = run([tools()[1], "-s", s, "pull", "/sdcard/mumu_shot.png", args.path], timeout=60)
    if r.returncode != 0:
        raise ToolError("pull 失败: %s%s" % (r.stdout, r.stderr))
    print(os.path.abspath(args.path))
    return 0


def cmd_forward(args):
    s = _serial(args)
    adb("forward", "tcp:%d" % args.local, "tcp:%d" % args.remote, serial=s, timeout=15)
    print("127.0.0.1:%d -> device %s tcp:%d" % (args.local, s, args.remote))
    return 0


def cmd_wait(args):
    s = args.serial or ("127.0.0.1:%d" % args.port if args.port else None)
    if not s:
        raise ToolError("需要 --serial 或 --port")
    port = int(s.rsplit(":", 1)[-1])
    print(wait_boot(port, timeout=args.timeout))
    return 0


def cmd_restart_adb(args):
    restart_adb(serial=args.serial, force=args.force)
    return 0


def cmd_port(args):
    print(server_port())
    return 0


def main():
    ap = argparse.ArgumentParser(description="MuMu (macOS) ADB 连接工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("list", help="列出实例与 adb_port")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("doctor", help="环境自检")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("port", help="MuMu 控制端口")
    p.set_defaults(func=cmd_port)

    p = sub.add_parser("connect", help="连接实例，输出 serial")
    p.add_argument("ref", help="index / 显示名 / adb_port / serial")
    p.add_argument("--no-open", action="store_true", help="实例没开时不要自动开机")
    p.add_argument("--timeout", type=float, default=BOOT_TIMEOUT)
    p.add_argument("--quiet", action="store_true", help="只输出 serial")
    p.set_defaults(func=cmd_connect)

    p = sub.add_parser("open", help="开机并等就绪，输出 serial")
    p.add_argument("ref")
    p.add_argument("--timeout", type=float, default=BOOT_TIMEOUT)
    p.set_defaults(func=cmd_open)

    p = sub.add_parser("close", help="关窗（不删除）")
    p.add_argument("ref")
    p.set_defaults(func=cmd_close)

    p = sub.add_parser("shell", help="在实例里执行 shell")
    p.add_argument("ref", nargs="?", help="index / 显示名")
    p.add_argument("cmd", nargs=argparse.REMAINDER)
    p.add_argument("--serial")
    p.add_argument("--timeout", type=float, default=60)
    p.set_defaults(func=cmd_shell)

    p = sub.add_parser("devices", help="adb devices -l")
    p.set_defaults(func=cmd_devices)

    for name, fn in (("tap", cmd_tap), ("swipe", cmd_swipe), ("key", cmd_key),
                     ("text", cmd_text), ("ui", cmd_ui), ("shot", cmd_shot),
                     ("forward", cmd_forward)):
        p = sub.add_parser(name)
        p.add_argument("ref", nargs="?", help="index / 显示名")
        p.add_argument("--serial")
        p.set_defaults(func=fn)
        if name == "tap":
            p.add_argument("x", type=int)
            p.add_argument("y", type=int)
        elif name == "swipe":
            p.add_argument("x1", type=int)
            p.add_argument("y1", type=int)
            p.add_argument("x2", type=int)
            p.add_argument("y2", type=int)
            p.add_argument("--duration", type=int, default=300)
        elif name == "key":
            p.add_argument("keycode")
        elif name == "text":
            p.add_argument("text")
        elif name == "shot":
            p.add_argument("path")
        elif name == "forward":
            p.add_argument("local", type=int)
            p.add_argument("remote", type=int)

    p = sub.add_parser("wait", help="等 sys.boot_completed=1")
    p.add_argument("--serial")
    p.add_argument("--port", type=int)
    p.add_argument("--timeout", type=float, default=BOOT_TIMEOUT)
    p.set_defaults(func=cmd_wait)

    p = sub.add_parser("restart-adb", help="kill-server / start-server")
    p.add_argument("--serial")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_restart_adb)

    args = ap.parse_args()
    try:
        tools()
        return args.func(args)
    except ToolError as e:
        print("错误: %s" % e, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
