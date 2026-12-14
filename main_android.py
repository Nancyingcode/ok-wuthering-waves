"""Launch the Android-only Qt task window for a running MuMu instance."""

import argparse
import os
from pathlib import Path
import sys

from scripts.mumu_daily import daily_config
from scripts.mumu_probe import MuMuProbe, mumu_config
from src.task.AndroidDailyTask import AndroidDailyClaimTask, AndroidDailyTask

ROOT = Path(__file__).resolve().parent


class AndroidWindow:
    def __init__(self, exit_event):
        self.exit_event = exit_event

    def on_show_main_window(self, window):
        window.navigate_tab('onetime')


def installed_manager():
    import winreg

    key = r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\MuMuPlayer'
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as entry:
            folder, _ = winreg.QueryValueEx(entry, 'InstallLocation')
    except OSError as exc:
        raise RuntimeError('Cannot find MuMuPlayer. Specify --manager PATH_TO_MuMuManager.exe') from exc
    return Path(folder) / 'nx_main' / 'MuMuManager.exe'


def android_config(manager, index=3, backend='ipc'):
    config = mumu_config(manager, index, backend, mcp=False)
    config.update(daily_config(tasks=(AndroidDailyTask, AndroidDailyClaimTask)))
    config.update({
        'gui': {'type': 'qt'},
        'gui_title': f'OK-WW Android · MuMu {index}',
        'gui_icon': str(ROOT / 'icons/icon.png'),
        'my_app': [__name__, 'AndroidWindow'],
        'version': 'dev',
        'check_mutex': True,
        'config_folder': 'configs',
        'screenshots_folder': str(ROOT / config['screenshots_folder']),
        'custom_tasks': False,
        'plugin': False,
    })
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manager', type=Path, help='Override the MuMuPlayer installation path')
    parser.add_argument('--index', type=int, default=3)
    parser.add_argument('--backend', choices=['ipc', 'adb'], default='ipc')
    args = parser.parse_args()
    if args.index < 0:
        parser.error('Require a non-negative index')
    config = android_config(args.manager or installed_manager(), args.index, args.backend)
    # Qt stores UI settings relative to cwd and uses it as the mutex identity.
    # Keep both independent of the PC launcher and other MuMu instances.
    directory = ROOT / 'configs/android' / f'mumu-{args.index}'
    directory.mkdir(parents=True, exist_ok=True)
    sys.argv[0] = str(Path(sys.argv[0]).resolve())
    os.chdir(directory)
    app = MuMuProbe(config)
    app.start()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        # pythonw has no console for startup failures before the Qt window exists.
        if sys.stderr is None:
            from ctypes import windll

            windll.user32.MessageBoxW(None, str(exc), 'OK-WW Android', 0x10)
        raise
