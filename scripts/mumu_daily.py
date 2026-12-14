"""Query CN daily activity in Cloud Wuthering Waves on a running 1280x720 MuMu instance.

Run from the repository root with the android extra installed:
python -m scripts.mumu_daily --manager PATH_TO_MuMuManager.exe --index 3
Add --claim only to collect earned task points and daily chests in this run.
Use --client native for the installed Android game instead of the cloud client.
"""

import argparse
import json
from pathlib import Path

from scripts.mumu_probe import MuMuProbe, mumu_config
from src.task.AndroidAutoCombatTask import AndroidAutoCombatTask
from src.task.AndroidCombatTask import AndroidCombatTask
from src.task.AndroidDailyTask import AndroidDailyClaimTask, AndroidDailyTask
from src.task.AndroidRewardTask import AndroidMailTask, AndroidRadioTask
from src.task.AndroidTask import PACKAGES

ANDROID_TASKS = (AndroidDailyTask, AndroidDailyClaimTask, AndroidMailTask, AndroidRadioTask,
                 AndroidCombatTask, AndroidAutoCombatTask)


def daily_config(client='cloud', *, tasks=(AndroidDailyTask,)):
    templates = Path(__file__).resolve().parents[1] / 'assets/android/templates'
    return {
        'client': client,
        'locale': 'zh_CN',
        'onetime_tasks': [[task.__module__, task.__name__] for task in tasks],
        'template_matching': {'template_folder': str(templates), 'default_threshold': 0.85},
        'ocr': {'lib': 'onnxocr', 'params': {'use_openvino': True, 'use_npu': False}},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     allow_abbrev=False)
    parser.add_argument('--manager', type=Path, required=True)
    parser.add_argument('--index', type=int, required=True)
    parser.add_argument('--client', choices=PACKAGES, default='cloud')
    parser.add_argument('--backend', choices=['ipc', 'adb'], default='ipc')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--mcp', action='store_true', help='Serve the task for local development')
    mode.add_argument('--claim', action='store_true', help='Collect already earned daily rewards')
    args = parser.parse_args()
    if args.index < 0:
        parser.error('Require a non-negative index')
    config = mumu_config(args.manager, args.index, args.backend, args.mcp)
    task_class = AndroidDailyClaimTask if args.claim else AndroidDailyTask
    tasks = ANDROID_TASKS if args.mcp and args.client == 'cloud' else (task_class,)
    app = MuMuProbe({**config, **daily_config(args.client, tasks=tasks)})
    try:
        app.device_manager.verify_target(PACKAGES[args.client])
        if args.mcp:
            app.start()
            return
        task = app.get_onetime_task(task_class)
        app.run_task(task)
        if task.report is None:
            raise RuntimeError('Daily task stopped without a confirmed return to the world')
        print(json.dumps(task.report, ensure_ascii=False), flush=True)
    finally:
        app.quit()
        app.device_manager.close()


if __name__ == '__main__':
    main()
