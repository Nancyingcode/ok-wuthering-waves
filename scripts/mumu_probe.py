"""Probe a running MuMu instance without starting the game or the PC task list.

From the repository root with the project dependencies installed, run
python -m scripts.mumu_probe --manager PATH_TO_MuMuManager.exe --index 3
    --backend ipc --package com.kurogame.mingchao

The default run only samples frames. For the optional CN startup touch check,
add --mcp and submit scripts/mumu_notice_probe.py via run_task. The screenshot,
report and MCP artifacts live under logs/mumu/<index>-<backend>/.
"""

import argparse
from datetime import datetime
import json
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
from ok import OK, og

from src.mumu import MuMuDeviceManager


class MuMuProbe(OK):
    def init_device_manager(self):
        self.device_manager = MuMuDeviceManager(self.config, self.exit_event, self.global_config)
        og.device_manager = self.device_manager


def mumu_config(manager, index, backend, mcp):
    directory = Path('logs/mumu') / f'{index}-{backend}'
    return {
        'manager': str(manager.resolve(strict=True)), 'index': index, 'backend': backend,
        'gui': None, 'check_mutex': False, 'config_folder': str(directory / 'configs'),
        'screenshots_folder': str(directory / 'screenshots'),
        'mcp': {'enabled': mcp, 'port': 0, 'artifact_directory': str(directory / 'mcp')},
    }


def sample_frames(capture, count):
    times = []
    previous = None
    black = repeated = missing = 0
    for _ in range(count):
        start = perf_counter()
        frame = capture.get_frame()
        times.append((perf_counter() - start) * 1000)
        if frame is None:
            missing += 1
            continue
        if frame.max() <= 3:
            black += 1
            continue
        if previous is not None:
            if previous.shape != frame.shape:
                raise RuntimeError('Screen orientation or size changed')
            repeated += int(np.array_equal(frame, previous))
        previous = frame
    if previous is None:
        raise RuntimeError('No usable frames')
    return previous, dict(frames=count, valid=count - missing - black, missing=missing, black=black,
                          repeated=repeated, size=list(previous.shape[1::-1]),
                          median_ms=round(float(np.median(times)), 2),
                          p95_ms=round(float(np.percentile(times, 95)), 2))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--manager', type=Path, required=True, help='Path to MuMuManager.exe')
    parser.add_argument('--index', type=int, required=True)
    parser.add_argument('--backend', choices=['adb', 'ipc'], default='adb')
    parser.add_argument('--package', help='Require this foreground package, without launching it')
    parser.add_argument('--frames', type=int, default=100)
    parser.add_argument('--mcp', action='store_true', help='Start the local development server after sampling')
    args = parser.parse_args()
    if args.index < 0 or not 1 <= args.frames <= 1000:
        parser.error('Require a non-negative index and 1 to 1000 frames')
    directory = Path('logs/mumu') / f'{args.index}-{args.backend}'
    output = directory / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    output.mkdir(parents=True)
    app = MuMuProbe(mumu_config(args.manager, args.index, args.backend, args.mcp))
    try:
        manager = app.device_manager
        package = manager.verify_target(args.package)
        frame, stats = sample_frames(manager.capture_method, args.frames)
        manager.verify_target(package)
        stats.update(index=args.index, address=manager.device.serial, backend=args.backend, package=package)
        if not cv2.imwrite(str(output / 'screen.png'), frame):
            raise IOError('Failed to save screenshot')
        report = json.dumps(stats, indent=2)
        (output / 'report.json').write_text(report, encoding='utf-8')
        print(output, report, flush=True)
        if stats['missing'] or stats['black']:
            raise RuntimeError('Invalid frames detected, see report.json')
        if args.mcp:
            app.start()
    finally:
        app.quit()
        app.device_manager.close()


if __name__ == '__main__':
    main()
