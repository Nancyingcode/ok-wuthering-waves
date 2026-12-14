"""MCP touch smoke test on the 1280x720 CN startup screen. No account required."""

import cv2
import numpy as np
from ok import BaseTask


PACKAGE = 'com.kurogame.mingchao'


def on_start_screen(gray):
    # The notice icon remains on screen behind the modal, but is dimmed.
    icon = gray[85:135, 1195:1227]
    title = gray[202:304, 551:731]
    return (0.14 < np.mean(icon > 170) < 0.35
            and 0.26 < np.mean(title > 170) < 0.40
            and gray[115:148, 785:1033].mean() < 90)


def notice_open(gray):
    header = gray[115:148, 785:1033]
    close = gray[109:141, 1037:1069]
    return header.mean() > 210 and 0.1 < np.mean(close < 160) < 0.6


def scroll_position(gray):
    # Check the header as well as the thumb so rotating banners cannot
    # count as a successful gesture.
    if not notice_open(gray) or gray[111:141, 395:543].mean() < 130:
        return None
    thumb = np.flatnonzero(gray[184:610, 1049:1052].max(axis=1) < 30)
    if len(thumb) >= 30 and np.all(np.diff(thumb) == 1):
        return int(thumb[0])


class Task(BaseTask):
    def reset_to_start(self):
        # Only recover the notice left by an interrupted test.
        if notice_open(self.observe('initial')):
            self.back(after_sleep=1)

    def observe(self, name, condition=None):
        manager = self.executor.device_manager
        manager.verify_target(PACKAGE)
        for _ in range(20):
            frame = self.next_frame()
            if frame is None or frame.shape[:2] != (720, 1280):
                raise RuntimeError('Expected a 1280x720 game screenshot')
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if condition is None or condition(gray):
                break
            self.sleep(0.4)
        else:
            raise RuntimeError(f'Timed out waiting for {name}')
        if not cv2.imwrite(str(self.artifact_directory / f'{name}.png'), frame):
            raise IOError('Cannot save evidence')
        manager.verify_target(PACKAGE)
        return gray

    def verify_start_state(self):
        return bool(on_start_screen(self.observe('start')))

    def run(self):
        self.click(1211, 102)
        self.observe('notice', notice_open)
        # Recommendations rotate automatically. The announcements tab has a static list.
        self.click(473, 121)
        self.observe('list', lambda gray: scroll_position(gray) == 0)
        self.swipe(702, 515, 702, 232, duration=0.4, after_sleep=1)
        after = scroll_position(self.observe('scrolled'))
        if after is None or after < 30:
            raise RuntimeError('Notice scrollbar did not advance')
        self.back()
        self.observe('returned', on_start_screen)
        return {'scroll_pixels': after}
