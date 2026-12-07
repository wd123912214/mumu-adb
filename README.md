# mumu-adb

MuMu 模拟器（macOS）实例的 ADB 连接与自动化工具 —— 一个给 AI agent 用的 skill（SKILL.md）+ 一个可独立使用的命令行脚本。

> MuMu 每个实例的 adb 端口是**开机时动态分配**的，`adb devices` 里还常挂着别的模拟器残留的 `emulator-5554`。直接 `adb shell` 一定打错设备。这个仓库解决的就是这件事。

## 它解决什么

```
mumutool info all            -> 找到该实例的 adb_port（只有 running 的实例才有）
adb connect 127.0.0.1:<port>
adb -s 127.0.0.1:<port> shell getprop sys.boot_completed   -> 等到 1
之后所有命令都带 -s 127.0.0.1:<port>
```

脚本把上面四步、端口漂移重试、`adb server` 卡死恢复、开机等待、多开实例解析全部封装好了。

## 快速开始

```bash
git clone https://github.com/<you>/mumu-adb.git
cd mumu-adb
python3 scripts/mumu_adb.py doctor      # 环境自检
python3 scripts/mumu_adb.py list        # 全部实例：index/name/state/adb_port/端口是否监听
```

不需要 `pip install`，只用标准库；也不需要 PATH 里有 `adb`（本机通常没有），脚本直接用 MuMu 自带的那份。

## 命令

```bash
S=./scripts/mumu_adb.py

python3 "$S" doctor                     # mumutool/adb/端口/设备/开机状态
python3 "$S" list                       # 实例列表
python3 "$S" connect 2                  # 按 index，自动开机 + 等 boot，输出 serial
python3 "$S" connect "我的安卓(1)"        # 按显示名
python3 "$S" connect 2 --quiet          # 只输出 serial，便于 S=$(...)
python3 "$S" shell 2 -- getprop ro.product.model
python3 "$S" tap 2 540 960
python3 "$S" swipe 2 540 1600 540 400 --duration 300
python3 "$S" key 2 KEYCODE_HOME
python3 "$S" text 2 hello
python3 "$S" ui 2                       # uiautomator dump 后 cat 回来，stdout 是 XML
python3 "$S" shot 2 /tmp/mumu.png       # screencap + pull，输出绝对路径
python3 "$S" forward 2 19096 9096       # 本地 19096 -> 设备 9096
python3 "$S" open 3                     # 只开机，等 running+enableScreen 再等 boot
python3 "$S" close 3                    # 关窗不删
python3 "$S" wait --port 16448          # 只等 sys.boot_completed=1
python3 "$S" restart-adb                # adb server 卡死时用（两次间隔 >=30s）
```

`ref` 参数接受四种写法：index（`2`）、显示名（`我的安卓(1)`）、adb_port（`16448`）、serial（`127.0.0.1:16448` / `emulator-5554`）。

## 作为 skill 安装

仓库同时是 skill 本体（`SKILL.md` 带 frontmatter），任何支持 skill 的 agent 都能直接加载：

```bash
# DeepSeek Harness
mkdir -p ~/.dsh/skills && cp -R mumu-adb ~/.dsh/skills/mumu-adb

# Claude / Cursor 风格
cp -R mumu-adb ~/.claude/skills/mumu-adb
```

装好后把 `SKILL.md` 里命令示例的 `$S` 指向安装路径：`S=~/.dsh/skills/mumu-adb/scripts/mumu_adb.py`。

## 必须知道的坑

1. **端口会变**：每次开机重新分配（同一实例本次 16448，下次可能 16460+）。不要缓存 serial，重新 `list` 或 `connect`。
2. **`-s` 必须带**：本机常见同时挂着 `emulator-5554` 和 `127.0.0.1:<port>`，不带 `-s` 会随机落到错误设备。
3. **只有 running 才有 adb_port**：stopped 的实例没有该字段。要连就先 `open <index>`，等 `state=running` 且 `state_detail.enableScreen=true`。
4. **boot 等待要容错**：开机阶段 TCP 端口先开、`getprop` 慢甚至超时都正常，只重试。只有 `adb devices` 自己也卡住才 `kill-server`，且两次重启间隔 ≥30s，否则会把正在开机的实例踢死。
5. **macOS 没有 `timeout` 命令**：`timeout 20 adb ...` 直接 `command not found`。脚本用 `subprocess(timeout=)`。
6. **坐标不能照抄**：不同实例分辨率不同（实测 1080x1920 与 1440x2560 都有）。点击前先 `wm size` / `screenshot` 核对。
7. **uiautomator 结果要 `cat` 回来**：`dump` 只写设备端文件；多开时 `pull` 到同一个临时目录会互相覆盖。
8. **无障碍点不动的界面走 ADB**：WebView / 游戏 / 权限弹窗用 `input tap`、`am force-stop`、`KEYCODE_APP_SWITCH` 更可靠。
9. **`invalidPort`**：说明 MuMu 主程序没起来，`open -a MuMuPlayer` 后重试，别当成实例不存在。
10. **多开并发**：每个实例独立 `-s` 可以并行，但共用一个 adb server，批量任务中途不要随意 `kill-server`。

## 故障排查

| 现象 | 处理 |
|---|---|
| `adb devices` 里没有实例 | 实例没 running → `list` 看 state；未运行先 `open <index>` |
| `connect` 报 `cannot connect` / `refused` | 端口还没监听，等 2-4s 重试；`adb_port` 变了就换新端口 |
| `connect` 成功但 `shell` 报 `offline` | `adb disconnect <serial>` 再 `connect`；重复则 `restart-adb` |
| 命令全部 `TimeoutExpired` 且 `adb devices` 也卡 | adb server 卡死 → `restart-adb`（间隔 ≥30s） |
| `mumutool info all` 返回空 / `invalidPort` | MuMu 主程序未启动：`open -a MuMuPlayer`，等 4s 重试 |
| 开机后 `getprop` 一直不是 1 | 等满 `BOOT_TIMEOUT=180s`；持续失败就重开实例 |

## 环境变量

| 变量 | 作用 |
|---|---|
| `MUMU_TOOL` | `mumutool` 路径，默认 `/Applications/MuMuPlayer.app/Contents/MacOS/mumutool` |
| `MUMU_ADB` | `adb` 路径，默认 MuMu 自带的 `tools/adb`；找不到时在 app 包里搜索 |

## 许可

MIT
