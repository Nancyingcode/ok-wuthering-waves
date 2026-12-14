"""Multi-touch on the active MuMu IPC capture connection."""

from contextlib import contextmanager
from time import monotonic


class MuMuTouch:
    def __init__(self, executor):
        self.executor = executor
        manager = executor.device_manager
        self.capture = manager.capture_method
        impl = getattr(self.capture, 'nemu_impl', None)
        self.ipc = getattr(impl, 'nemu_ipc', None)
        if not self.ipc or self.ipc.instance_id != manager.index or self.ipc.display_id != 0:
            raise RuntimeError('Combat controls require MuMu IPC on the selected display')
        self.handle = self.ipc.connect_id
        try:
            self.down = self.ipc.lib.nemu_input_event_finger_touch_down
            self.up = self.ipc.lib.nemu_input_event_finger_touch_up
        except AttributeError as exc:
            raise RuntimeError('MuMu IPC multi-touch is unavailable') from exc
        self.active = set()

    def check(self):
        # A paused executor can wait indefinitely. Unwind held contacts first.
        self.executor.check_enabled(check_pause=False)
        task = self.executor.current_task
        if self.executor.blocked_by_pause() or (task and task.paused) or self.executor.exit_event.is_set():
            raise RuntimeError('Gesture interrupted')
        capture_changed = self.executor.device_manager.capture_method is not self.capture
        if capture_changed or not self.handle or self.ipc.connect_id != self.handle:
            raise RuntimeError('MuMu IPC connection changed')

    def hold(self, seconds):
        end = monotonic() + seconds
        self.check()
        while (remaining := end - monotonic()) > 0:
            self.executor.exit_event.wait(min(remaining, 0.025))
            self.check()

    @contextmanager
    def finger(self, slot, x, y):
        if slot not in (1, 2) or slot in self.active:
            raise ValueError('Invalid or occupied finger slot')

        attempted = False

        def move(px, py):
            nonlocal attempted
            self.check()
            if slot not in self.active or not (0 <= px < 1280 and 0 <= py < 720):
                raise ValueError('Invalid touch')
            # MuMu treats a second down on the same slot as motion. Never
            # replay a failed native call on a newly connected instance.
            attempted = True
            if self.down(self.handle, 0, slot, int(px), int(py)) != 0:
                raise RuntimeError(f'MuMu IPC finger {slot} down failed')

        self.active.add(slot)
        try:
            move(x, y)
            yield move
        finally:
            self.active.remove(slot)
            if attempted and self.ipc.connect_id == self.handle:
                if self.up(self.handle, 0, slot) != 0:
                    raise RuntimeError(f'MuMu IPC finger {slot} release failed')
