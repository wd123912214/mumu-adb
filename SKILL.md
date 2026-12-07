---
name: mumu-adb
description: Connect to MuMu emulator instances on macOS over ADB — resolve each instance's dynamic adb_port via mumutool, adb connect 127.0.0.1:<port>, wait for sys.boot_completed, then run shell/uiautomator/input/screencap/forward. Use when the task mentions MuMu模拟器, mumutool, adb_port, 模拟器 adb 连接, 克隆机自动化, 多开实例调试, or when adb/emulator-5554 is the wrong device and a specific MuMu instance must be targeted. Also for 重置窗口/抹除APP/一键改机 style host-side tapping that accessibility cannot do.
---

# MuMu 模拟器 ADB 连接（macOS）

MuMu 每个实例的 adb 端口是**开机时动态分配**的，不是固定的 5555；而且 `adb devices` 里往往还挂着一个 Windows/别的模拟器残留的 `emulator-5554`。所以"直接 `adb shell`"一定打错设备。

正确链路只有四步：

```
mumutool info all            -> 该实例的 adb_port（只有 running 的实例才有）
adb connect 127.0.0.1:<port>
adb -s 127.0.0.1:<port> shell getprop sys.boot_completed   -> 等到 1
之后所有命令都带 -s 127.0.0.1:<port>
```

## 现成工具（优先用，不要手敲）

```bash
S=./scripts/mumu_adb.py                       # 装为 skill 后改成 ~/.dsh/skills/mumu-adb/scripts/mumu_adb.py

python3 "$S" doctor                     # 环境自检：mumutool/adb/端口/设备/开机状态
python3 "$S" list                       # 全部实例：index/name/state/adb_port/端口是否已监听
python3 "$S" connect 2                  # 按 index，自动开机+等 boot，输出 serial
python3 "$S" connect "我的安卓(1)"        # 按显示名
python3 "$S" connect 2 --quiet          # 只输出 serial，便于 S=$(...)
python3 "$S" shell 2 -- getprop ro.product.model
python3 "$S" tap 2 540 960
python3 "$S" swipe 2 540 1600 540 400
python3 "$S" key 2 KEYCODE_HOME
python3 "$S" text 2 hello
python3 "$S" ui 2                       # uiautomator dump 后 cat 回来，stdout 是 XML
python3 "$S" shot 2 /tmp/mumu.png       # screencap + pull
python3 "$S" forward 2 19096 9096       # 本地 19096 -> 设备 9096（AScript/HTTP 服务）
python3 "$S" open 3                     # 只开机，等 running+enableScreen 再等 boot
python3 "$S" close 3                    # 关窗不删
python3 "$S" restart-adb                # adb server 卡死时用
```

`ref` 参数接受四种写法：index（`2`）、显示名（`我的安卓(1)`）、adb_port（`16448`）、serial（`127.0.0.1:16448` / `emulator-5554`）。

## 手工等价命令（不依赖脚本时）

```bash
MUMU=/Applications/MuMuPlayer.app/Contents/MacOS/mumutool
ADB=/Applications/MuMuPlayer.app/Contents/MacOS/MuMuEmulator.app/Contents/MacOS/tools/adb

"$MUMU" info all        # JSON：return.results[].{index,name,state,adb_port,state_detail.enableScreen}
"$MUMU" open 2          # 开机；没开就没有 adb_port
"$ADB" connect 127.0.0.1:16448
"$ADB" -s 127.0.0.1:16448 shell getprop sys.boot_completed   # 1 才算可用
```

本机 **PATH 里没有 `adb`**（`which adb` 为空是正常的），必须用 MuMu 自带的那份；版本不一致时 `server` 会互踢。

## 必须知道的坑

1. **端口会变**：每次开机重新分配（同一实例本次 16448，下次可能 16460+）。不要缓存 serial，重新 `list` 或 `connect`。
2. **`-s` 必须带**：本机常见同时挂着 `emulator-5554` 和 `127.0.0.1:<port>`，不带 `-s` 会随机落到错误设备。
3. **只有 running 才有 adb_port**：`info all` 里 stopped 的实例没有该字段。要连就先 `mumutool open <index>`，等 `state=running` 且 `state_detail.enableScreen=true`。
4. **boot 等待要容错**：开机阶段 TCP 端口先开、`getprop` 慢甚至超时都是正常的，只重试。只有 `adb devices` 自己也卡住（`_adb_hung`）才 `kill-server`，且两次重启间隔 ≥30s，否则会把正在开机的实例踢死。
5. **macOS 没有 `timeout` 命令**：`timeout 20 adb ...` 会直接 `command not found`。用 Python `subprocess(timeout=)` 或后台任务 + `kill`。
6. **坐标不能照抄**：不同实例分辨率不同（本机实测 1080x1920 与 1440x2560 都有）。点击前先 `wm size` / `screenshot` 核对；固定坐标只对特定机型成立。
7. **uiautomator 结果要 `cat` 回来**：`uiautomator dump /sdcard/uidump.xml` 只写设备端文件，再 `adb shell cat /sdcard/uidump.xml` 取内容；不要用 `pull` 到临时目录再读（多开时会互相覆盖）。
8. **无障碍点不动的界面走 ADB**：WebView/游戏/权限弹窗用 `input tap`、`am force-stop`、`KEYCODE_APP_SWITCH` 比 AScript 选择器可靠；AScript 的投屏弹窗（"立即开始/取消"）也在 `com.android.systemui` 层，必须宿主机侧点。
9. **`invalidPort`**：`mumutool` 报这个说明 MuMu 主程序没起来，`open -a MuMuPlayer` 后重试，别当成实例不存在。
10. **多开并发**：每个实例独立 `-s`，可以并行；但所有实例共用一个 adb server，重启 server 会影响全部，不要在批量任务中途随意 `kill-server`。

## 故障排查

| 现象 | 处理 |
|---|---|
| `adb devices` 里没有实例 | 实例没 running → `list` 看 state；未运行先 `open <index>` |
| `connect` 报 `cannot connect` / `refused` | 端口还没监听，等 2-4s 重试；`adb_port` 变了就换新端口 |
| `connect` 成功但 `shell` 报 `offline` | `adb disconnect <serial>` 再 `connect`；重复则 `restart-adb` |
| 命令全部 `TimeoutExpired` 且 `adb devices` 也卡 | adb server 卡死 → `restart-adb`（间隔 ≥30s） |
| `mumutool info all` 返回空/`invalidPort` | MuMu 主程序未启动：`open -a MuMuPlayer`，等 4s 重试 |
| 开机后 `getprop` 一直不是 1 | 等满 `BOOT_TIMEOUT=180s`；持续失败就 `restart <index>` 重开实例 |

## 溯源

方法原始实现是一份 MuMu 多开编排脚本（`ADB` 常量、`wait_boot_completed`、`adb()`、`restart_adb`、`reset_window_via_adb` 等函数），本 skill 把其中可复用的部分抽成了 `scripts/mumu_adb.py`。改 MuMu 版本或装到别的 Mac 时，先改脚本顶部的 `MUMU_TOOL` / `MUMU_ADB` 环境变量或候选路径，再跑 `doctor`。
