import base64
import json
import time
from pathlib import Path, PureWindowsPath
from typing import NamedTuple

from ok import Logger, og
from ok.core.notifications import alert_error
from ok.task.exceptions import CaptureBusyException, CaptureException, FinishedException

logger = Logger.get_logger(__name__)
GAME_PACKAGES = ('sd', 'hd', 'uhd')
GAME_ASSETS_QUALITY_ERROR = 'Failed to read game assets quality config. Starting with HD assets.'


class _UpdateClient(NamedTuple):
    device: dict
    capture: object
    window: object
    path: PureWindowsPath
    hwnd: int

    def selected(self, executor):
        manager = executor.device_manager
        return (manager.get_preferred_device() is self.device and self.device.get('device') == 'windows'
                and manager.hwnd_window is self.window and executor.method is self.capture
                and self.capture.hwnd_window is self.window)

    def matches(self, executor, hwnd):
        if not self.selected(executor) or not self.window.exists or self.window.hwnd != hwnd:
            return False
        configured = self.device.get('full_path')
        return (PureWindowsPath(self.window.exe_full_path or '') == self.path
                and (not configured or PureWindowsPath(configured) == self.path))


def get_update_client(executor):
    """Only the current Windows capture can identify the client being updated."""
    manager = executor.device_manager
    device = manager.get_preferred_device()
    if not device or device.get('device') != 'windows':
        return None
    window = manager.hwnd_window
    capture = executor.method
    if not window or getattr(capture, 'hwnd_window', None) is not window:
        return None
    if not window.exists or not window.hwnd or not window.exe_full_path:
        return None
    path = PureWindowsPath(window.exe_full_path)
    if not path.is_absolute() or path.name.casefold() != 'client-win64-shipping.exe':
        return None
    client = _UpdateClient(device, capture, window, path, window.hwnd)
    return client if client.matches(executor, client.hwnd) else None


def wait_for_update_restart(executor, old, deadline):
    """Wait for the existing capture to follow the updated game, without refreshing devices."""
    while time.monotonic() < deadline:
        if executor.exit_event.is_set():
            raise FinishedException()
        executor.check_enabled(check_pause=False)
        if not old.selected(executor):
            return False

        # 2.0.22 的窗口线程会自行跟踪新句柄。全局刷新会枚举安卓设备并可能重选设备。
        hwnd = old.window.hwnd
        new_window = hwnd and hwnd != old.hwnd and old.window.exists
        if new_window and not executor.blocked_by_pause():
            if not old.matches(executor, hwnd):
                return False
            # WGC 在取帧时才重建帧池，不能先用 connected() 拦住首帧。
            probe = getattr(old.capture, 'get_frame_for_probe', None)
            try:
                remaining = max(0, deadline - time.monotonic())
                frame = probe(min(1, remaining)) if probe else old.capture.get_frame()
            except (CaptureBusyException, CaptureException):
                frame = None
            if executor.exit_event.is_set():
                raise FinishedException()
            if frame is not None:
                executor.check_enabled(check_pause=False)
                return time.monotonic() < deadline and old.matches(executor, hwnd)

        # Task.sleep 在前台交互失去窗口时可能阻塞，直接等待可取消的退出事件。
        executor.exit_event.wait(min(1, max(0, deadline - time.monotonic())))
    return False


def _read_launcher_config(path, encoded=False):
    try:
        data = path.read_bytes()
        if encoded:
            # Kuro's launcher stores its UI state as Base64 with an XOR mask.
            data = bytes(value ^ 0x63 for value in base64.b64decode(data, validate=True))
        config = json.loads(data.decode('utf-8-sig'))
        return config if isinstance(config, dict) else {}
    except (OSError, ValueError, UnicodeError) as error:
        logger.debug(f'Could not read launcher config {path}: {error}')
        return {}


def detect_game_package(game_exe_path):
    """Read the selected Wuthering Waves bundle from this installation's launcher."""
    game_folder = Path(game_exe_path).parent
    state = _read_launcher_config(
        game_folder.parent / 'kr_game_cache' / 'platform_ui_state.bin', encoded=True,
    )
    active = state.get('activeGameScope')
    recent_games = state.get('recentGames')
    recent = recent_games.get('Aki') if isinstance(recent_games, dict) else None
    for scope in (active, recent):
        if not isinstance(scope, dict):
            continue
        if scope is active and scope.get('gameIdentity') != 'Aki':
            continue
        package = scope.get('bundleName')
        if isinstance(package, str) and package.lower() in GAME_PACKAGES:
            return package.lower()

    # A download manifest can identify the package only when it is unambiguous.
    manifest = _read_launcher_config(game_folder / 'launcherDownloadConfig.json')
    bundles = manifest.get('bundles')
    if isinstance(bundles, dict):
        packages = {name.lower() for name in bundles if name.lower() in GAME_PACKAGES}
        if len(packages) == 1:
            return packages.pop()
    return None


def get_game_launch_arguments():
    """Detect the launcher selection on each launch, alerting and using HD on failure."""
    device_manager = getattr(og, 'device_manager', None)
    if device_manager is not None:
        device = device_manager.get_preferred_device()
        if device and device.get('device') == 'windows':
            game_exe_path = device_manager.get_exe_path(device)
            if game_exe_path and (package := detect_game_package(game_exe_path)):
                logger.info(f'Detected game package {package} from launcher config')
                return f'-krqlv={package}'
    logger.warning(GAME_ASSETS_QUALITY_ERROR)
    app = getattr(og, 'app', None)
    message = app.tr(GAME_ASSETS_QUALITY_ERROR) if app is not None else GAME_ASSETS_QUALITY_ERROR
    alert_error(message, tray=True)
    return '-krqlv=hd'
