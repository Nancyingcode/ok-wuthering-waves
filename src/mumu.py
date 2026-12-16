"""MuMu connection and task registration shared by the desktop app and CLI."""

import json
from pathlib import Path
import re
import subprocess
from types import SimpleNamespace

from ok import Config
from ok.device.DeviceManager import DeviceManager

from src.task.AndroidAutoCombatTask import AndroidAutoCombatTask
from src.task.AndroidCombatTask import AndroidCombatTask
from src.task.AndroidDailyRoutineTask import AndroidDailyRoutineTask
from src.task.AndroidDailyTask import AndroidDailyClaimTask, AndroidDailyTask
from src.task.AndroidDomainTask import AndroidDomainTask
from src.task.AndroidFarmEchoTask import AndroidFarmEchoTask
from src.task.AndroidResidentCombatTask import AndroidResidentCombatTask
from src.task.AndroidRewardTask import AndroidMailTask, AndroidRadioTask

ANDROID_TASKS = (AndroidDailyTask, AndroidDailyClaimTask, AndroidMailTask, AndroidRadioTask,
                 AndroidCombatTask, AndroidAutoCombatTask, AndroidFarmEchoTask, AndroidDomainTask,
                 AndroidDailyRoutineTask)


def android_config():
    config = daily_config(tasks=ANDROID_TASKS)
    config['trigger_tasks'] = [[AndroidResidentCombatTask.__module__, AndroidResidentCombatTask.__name__]]
    return config


def daily_config(client='cloud', *, tasks=(AndroidDailyTask,)):
    templates = Path(__file__).resolve().parents[1] / 'assets/android/templates'
    return {
        'client': client,
        'locale': 'zh_CN',
        'onetime_tasks': [[task.__module__, task.__name__] for task in tasks],
        'template_matching': {'template_folder': str(templates), 'default_threshold': 0.85},
        'ocr': {'lib': 'onnxocr', 'params': {'use_openvino': True, 'use_npu': False}},
    }


def installed_manager():
    import winreg

    key = r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\MuMuPlayer'
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as entry:
            folder, _ = winreg.QueryValueEx(entry, 'InstallLocation')
    except OSError as exc:
        raise RuntimeError('Cannot find MuMuPlayer. Select MuMuManager.exe') from exc
    return Path(folder) / 'nx_main' / 'MuMuManager.exe'


def instance_info(manager, index):
    result = subprocess.run(
        [str(manager), 'info', '-v', str(index)], capture_output=True, check=True,
        creationflags=subprocess.CREATE_NO_WINDOW, timeout=10,
    )
    info = json.loads(result.stdout)
    if info.get('error_code') != 0 or str(info.get('index')) != str(index):
        raise RuntimeError(f'Cannot identify MuMu instance {index}')
    if info.get('is_android_started') is not True or info.get('adb_host_ip') != '127.0.0.1':
        raise RuntimeError(f'MuMu {index} is not running with local ADB')
    port = info.get('adb_port')
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise RuntimeError(f'Invalid ADB port for MuMu {index}')
    return info


class MuMuDeviceManager(DeviceManager):
    """Pin capture and input to the same instance, even when other ADB devices appear."""

    def __init__(self, config, exit_event, global_config):
        from adbutils import AdbClient
        from ok.alas.emulator_windows import Emulator

        self.manager = Path(config['manager'])
        self.index = config['index']
        self.instance = instance_info(self.manager, self.index)
        address = f"127.0.0.1:{self.instance['adb_port']}"
        # The default discovery path can select another online device and restart
        # shared adb processes on errors. Only connect to the requested endpoint.
        client = AdbClient(host='127.0.0.1', socket_timeout=5)
        client.connect(address, timeout=5)
        self.bound_device = client.device(serial=address)
        if self.bound_device.get_state() != 'device':
            raise RuntimeError(f'{address} is offline')
        name = f"MuMuPlayer-{self.instance['android_version']}-{self.index}"
        # Qt checks the emulator type before offering IPC in the capture list.
        emulator = SimpleNamespace(name=name, player_id=self.index, path=str(self.manager), type=Emulator.MuMuPlayer12)
        super().__init__(config, exit_event, global_config)
        self._adb = client
        self.task_folder = config.get('config_folder')
        self.device_dict[name] = dict(address=address, device='adb', connected=True, imei=name,
                                      nick=name, player_id=self.index, emulator=emulator)
        try:
            # DeviceManager defaults to the PC settings file in a shared GUI.
            self.config = Config('devices', self.config.default, folder=self.task_folder)
            self.config['preferred'] = name
            self.config['capture'] = config['backend']
            self.do_start(notify=False)
        except Exception:
            self.close()
            raise

    def close(self):
        self.handler.stop()
        super().close()

    @property
    def device(self):
        return self.bound_device

    def do_refresh(self, current=False):
        from ok.core.events import communicate

        # Starting a registered task also requests a refresh. Keep discovery
        # pinned even if a second emulator connected after initialization.
        device = self.get_preferred_device()
        try:
            self.verify_target(None)
            device['connected'] = True
        except Exception:
            device['connected'] = False
            raise
        finally:
            communicate.adb_devices.emit(True)

    def verify_target(self, package):
        current = instance_info(self.manager, self.index)
        if any(current[key] != self.instance[key] for key in ('pid', 'adb_port', 'android_version')):
            raise RuntimeError('MuMu instance changed during the probe')
        # On MuMu Android 15 app_current() falls through to a multi-second
        # activity dump. Check window focus before each input instead, until
        # adbutils supports the displays output directly.
        displays = self.device.shell(['dumpsys', 'window', 'displays'])
        if 'mCurrentFocus=' in displays:
            matches = re.findall(r'mCurrentFocus=Window\{\S+ u\d+ ([\w.]+)/', displays)
            if len(matches) != 1 or displays.count('mCurrentFocus=') != 1:
                raise RuntimeError('Cannot identify the foreground app')
            foreground = matches[0]
        else:
            app = self.device.app_current()
            foreground = app.package if app else None
        if not foreground:
            raise RuntimeError('Cannot identify the foreground app')
        if package and foreground != package:
            raise RuntimeError(f'Expected {package}, found {foreground}')
        return foreground
