# MuMu 安卓每日活跃度

在 Windows 电脑的仓库根目录运行 Python。先在 MuMu 里手动进入国服简体中文大世界，保持游戏在模拟器前台。当前只验证了 1280×720 横屏和默认触控布局。云鸣潮的浮窗需避开指南入口和列表按钮。脚本不会自动登录、购买时长、执行战斗或消耗波片。

## 运行

项目虚拟环境需包含 `pyproject.toml` 的 `android` 扩展及原有 OCR 依赖。已有完整开发环境可以用 `.\.venv\Scripts\python.exe -m pip install "ok-script[adb]==2.0.22"` 补齐模拟器依赖。

以下示例选定 3 号实例。把路径替换为本机的 MuMuManager.exe。

```powershell
$manager = 'E:/game/MuMuPlayer/nx_main/MuMuManager.exe'
.\.venv\Scripts\python.exe -m scripts.mumu_daily --manager $manager --index 3
```

默认只查询。需要领取已完成任务的积分和已解锁的活跃度宝箱时，单独运行一次带 `--claim` 的命令。

```powershell
.\.venv\Scripts\python.exe -m scripts.mumu_daily --manager $manager --index 3 --claim
```

- 默认客户端 `cloud` 对应 `com.kuro.cloudgame`。原生安卓包 `com.kurogame.mingchao` 需指定 `--client native`。
- 默认通过 MuMu IPC 截图、点击和滑动。ADB 用于核对实例和前台包名。指定 `--backend adb` 才会改用 ADB 采集及输入。
- 在大世界优先点击指南，快捷入口不可见时尝试终端。若指南打开周度游历，先切到活跃度。任务结束会返回大世界。
- 活跃度达到 100 后停止领取任务积分，已解锁的宝箱仍会检查。只在目标有可领标记且进度一致时点击，出现奖励结算后复查勾选状态。结果不明时停止，先检查游戏画面再决定是否重跑。

## 读取结果

查看控制台中的 JSON 行。`initial_activity` 和 `activity` 分别记录开始和结束时的活跃度，可能超过 100。`waveplates` 是每日累计消耗波片任务的分子，目标为 180。`task_claimable` 表示任务列表首行是否可领取。`chests` 的键是奖励门槛，值为 `locked`、`ready`、`claimed` 或 `unknown`。`collected` 只列出本次新确认领取的宝箱门槛。无法识别的数值为 `null`。

## 回归

```powershell
.\.venv\Scripts\python.exe run_test.py tests/test_android_daily.py tests/test_mumu_probe.py
```

原图和 COCO 标注在 `ok_templates/android/`，用 ok-script 的 `generate_templates` 导出到 `assets/android/templates/`。额外回放样本在 `tests/images/android/`。调试前可用 `scripts.mumu_probe` 单独检查连接。原始诊断截图和 MCP 日志位于 `logs/mumu/`，可能包含账号信息，请勿直接分享。
