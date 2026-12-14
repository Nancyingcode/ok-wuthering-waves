# MuMu 安卓云鸣潮任务

在 Windows 电脑的仓库根目录运行 Python。先在 MuMu 里手动进入国服简体中文大世界，保持游戏在模拟器前台。当前适配 1280×720 横屏，支持默认触控布局和云鸣潮的手柄提示布局。云鸣潮的浮窗需避开菜单入口和列表按钮。脚本不会自动登录、购买时长、执行战斗或消耗波片。

## Qt 任务界面

项目虚拟环境需包含 `pyproject.toml` 的 `android` 扩展及原有 OCR 依赖。已有完整开发环境可以用 `.\.venv\Scripts\python.exe -m pip install "ok-script[adb]==2.0.22"` 补齐模拟器依赖。

在 PowerShell 中启动独立的安卓窗口。默认从注册表查找 MuMuPlayer，选用 3 号实例、云鸣潮和 IPC。

```powershell
.\.venv\Scripts\pythonw.exe .\main_android.py
```

打开「任务」页，在相应卡片上点击「开始」。打开窗口本身不会领奖。

- **查询每日进度** 读取活跃度、波片消耗、任务积分和各档宝箱状态，保留可领取奖励。
- **领取每日奖励** 复核可领取项后操作，展示活跃度变化和本次领取的宝箱档位。再次启动查询仍为只读。
- **领取邮件奖励** 打开终端的邮箱，检查「全部邮件」中可见的未领取附件。有附件时点一次「全部领取」，核对结算和附件状态。打开邮箱可能将首封邮件标为已读，任务不会删除邮件。
- **领取先约电台奖励** 先在电台任务页领取经验，复核等级和经验变化后再检查等级奖励。仅在对应页签有红点且识别到「一键领取」时点击。不会购买等级、解锁付费频道或代选自选奖励。

信息表中 `?` 表示无法确认，`—` 表示没有对应档位。邮件和电台分项显示本次是否领取，已领时重跑会跳过。停止会中断当前操作，已经领取的奖励不会撤销。可从大世界、终端或对应任务页面重新开始。邮箱请保持「全部邮件」并回到列表顶部。遇到登录、断线、自选奖励或未知弹窗，请先手动处理。

采集页的「原生」选项对应 MuMu IPC。交互栏显示框架的 ADBInteraction，选中 IPC 时点击和滑动也使用 IPC。找不到安装路径时可加 `--manager 'E:/game/MuMuPlayer/nx_main/MuMuManager.exe'`。实例重启后请重新打开安卓窗口。开发调试时可换用 `python.exe` 查看控制台输出。

安卓窗口的运行目录位于 `configs/android/mumu-3/`，与 PC 入口隔离。请勿在同一实例同时执行命令行任务和 Qt 任务。

## 验证战斗操作

第五张任务卡「验证战斗操作」是一次性实机测试。仅支持 MuMu IPC、1280×720 默认触屏布局，要求大世界右侧能看到两名候补队友。切到触屏布局，找前方有空地的安全位置，等角色站稳且共鸣技能可用后再开始。请勿同时手动操作。

1. 短推虚拟摇杆，保持前进时用第二指按跳跃。同一帧出现前推标记和跳跃键光圈才算通过。
2. 落地后短按共鸣技能，检查冷却倒计时。没有明确冷却标记的角色可能无法通过。
3. 切换至第一名候补队友，比较两张头像的位置，再切回原角色并复核。信息表逐项显示通过的操作。

测试会改变角色位置并使用技能，不会自动走回起点。停止时会释放按住的触点。若在切人后停止或界面变化导致头像无法确认，需手动检查当前角色。无法确认按键反馈时不重试，不回退到 ADB 模拟双指。此任务不包含自动战斗或副本流程。

## 命令行（仅每日活跃度）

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
.\.venv\Scripts\python.exe run_test.py tests/test_android_daily.py tests/test_android_combat.py tests/test_mumu_probe.py
```

原图和 COCO 标注在 `ok_templates/android/`，用 ok-script 的 `generate_templates` 导出到 `assets/android/templates/`。额外回放样本在 `tests/images/android/`。调试前可用 `scripts.mumu_probe` 单独检查连接。原始诊断截图和 MCP 日志位于 `logs/mumu/`，可能包含账号信息，请勿直接分享。
