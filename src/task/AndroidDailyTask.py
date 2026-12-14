"""MuMu CN daily activity. The PC task's startup hooks and combat flow do not apply."""

import re

import cv2
import numpy as np
from ok import BaseTask, Box

PACKAGES = {'cloud': 'com.kuro.cloudgame', 'native': 'com.kurogame.mingchao'}
CHESTS = {20: 502, 40: 673, 60: 843, 80: 1014, 100: 1184}


def enlarge_digits(image):
    return cv2.resize(image, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)


def read_number(boxes, pattern, maximum=None):
    values = [int(match[1]) for box in boxes if (match := re.fullmatch(pattern, box.name))]
    if len(values) == 1 and (maximum is None or values[0] <= maximum):
        return values[0]


class AndroidDailyTask(BaseTask):
    report = None
    claim_rewards = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Check daily activity'
        self.description = 'Read activity, Waveplates and chest status without collecting rewards.'

    def verify_target(self):
        package = PACKAGES[self.executor.config['client']]
        self.executor.device_manager.verify_target(package)

    def page(self, frame):
        if frame is None or frame.shape != (720, 1280, 3):
            raise RuntimeError('Expected a 1280x720 MuMu game frame')

        def visible(name):
            box = self.find_one(name, frame=frame)
            if box is None:
                return False
            # Normalized template scores stay high under the disconnect overlay.
            return np.mean(box.crop_frame(frame).min(axis=2) > 210) > 0.05

        if visible('world_terminal') and visible('world_run'):
            return 'world'
        if visible('terminal_book') and visible('terminal_guide') and visible('terminal_close'):
            return 'terminal'
        if visible('guide_title') and visible('guide_close'):
            # Weekly travel has a similar counter and chests at the same height.
            if visible('daily_tab') and visible('daily_activity'):
                return 'daily'
            if visible('weekly_tab') and self.find_one('daily_inactive', frame=frame):
                return 'weekly'
        if visible('reward_obtained') and self.find_one('reward_continue', frame=frame):
            return 'reward'
        return None

    def verified_frame(self, expected):
        self.verify_target()
        frame = self.next_frame()
        if self.page(frame) != expected:
            raise RuntimeError(f'Expected {expected}, screen changed or blocked')
        return frame

    def wait_page(self, *pages):
        def check():
            page = self.page(self.frame)
            return page if page in pages else None

        page = self.wait_until(check, time_out=6, settle_time=0.2, pre_action=lambda: self.sleep(0.12))
        if not page:
            raise RuntimeError(f'Could not confirm {pages}')
        return page

    def navigate(self, page, name, *destinations):
        frame = self.verified_frame(page)
        target = self.find_one(name, frame=frame)
        self.click_box(target, raise_if_not_found=True, after_sleep=0.3)
        return self.wait_page(*destinations)

    def open_daily(self):
        page = self.wait_page('world', 'terminal', 'weekly', 'daily')
        if page == 'world':
            frame = self.verified_frame('world')
            if self.find_one('world_guide', frame=frame):
                page = self.navigate('world', 'world_guide', 'daily', 'weekly')
            else:
                page = self.navigate('world', 'world_terminal', 'terminal')
        if page == 'terminal':
            page = self.navigate('terminal', 'terminal_guide', 'daily', 'weekly')
        if page == 'weekly':
            self.navigate('weekly', 'daily_inactive', 'daily')

    def return_to_world(self):
        page = self.navigate('daily', 'guide_close', 'terminal', 'world')
        if page == 'terminal':
            self.navigate('terminal', 'terminal_close', 'world')
        self.verified_frame('world')

    def activity(self, frame):
        # The last chest unlocks at 100 but the counter can go past it.
        boxes = self.ocr(frame=frame, box=Box(243, 600, 89, 35), threshold=0.85, frame_processor=enlarge_digits)
        return read_number(boxes, r'([0-9]{1,3})')

    def waveplates(self, frame):
        boxes = self.ocr(frame=frame, box=Box(280, 139, 340, 432), threshold=0.85)
        return read_number(boxes, r'([0-9]{1,3})/180', 180)

    @staticmethod
    def scroll_thumb(frame):
        track = frame[137:577, 1246:1250]
        rows = np.flatnonzero(track.mean(axis=(1, 2)) > 170)
        if 100 <= len(rows) <= 220 and np.all(np.diff(rows) == 1):
            return int(rows[0]), int(rows[-1])

    def scroll_tasks(self, *, to_top):
        thumb = self.scroll_thumb(self.verified_frame('daily'))
        if not thumb:
            return None
        # Pause before lifting the finger so inertia does not skip the middle
        # rows. Swipe only the blank space between task labels and buttons.
        start, end = (205, 525) if to_top else (525, 205)
        self.swipe(770, start, 770, end, duration=0.55, settle_time=0.35, after_sleep=0.25)

        def moved():
            frame = self.frame
            if self.page(frame) != 'daily':
                return False
            current = self.scroll_thumb(frame)
            if not current:
                return False
            return current[0] < thumb[0] - 5 if to_top else current[0] > thumb[0] + 5

        if self.wait_until(moved, time_out=3, settle_time=0.25, pre_action=lambda: self.sleep(0.12)):
            return self.verified_frame('daily')

    def first_page(self):
        frame = self.verified_frame('daily')
        for _ in range(4):
            thumb = self.scroll_thumb(frame)
            if not thumb:
                break
            if thumb[0] <= 5:
                return frame
            frame = self.scroll_tasks(to_top=True)
            if frame is None:
                break
        raise RuntimeError('Could not confirm the top of the daily task list')

    def find_waveplates(self):
        # The completed row can move from the first screen to any later page.
        for _ in range(4):
            frame = self.scroll_tasks(to_top=False)
            if frame is None:
                break
            value = self.waveplates(frame)
            thumb = self.scroll_thumb(frame)
            if value is not None or not thumb or thumb[1] >= 434:
                return value

    def claim_button(self, frame):
        button = self.find_one('daily_claim', frame=frame, threshold=0.93)
        if button:
            blue, green, red = button.crop_frame(frame).mean(axis=(0, 1))
            if min(red, green) > 190 and green - blue > 25:
                return button

    def ready_chest(self, frame, milestone):
        x = CHESTS[milestone]
        dot = self.find_one('chest_dot', frame=frame, box=Box(x + 10, 600, 26, 26))
        if dot:
            return self.find_one('chest_ready', frame=frame, box=Box(x - 23, 619, 46, 40))

    def chest_state(self, frame, milestone):
        x = CHESTS[milestone]
        if self.ready_chest(frame, milestone):
            return 'ready'
        if self.find_one('chest_claimed', frame=frame, box=Box(x - 23, 617, 46, 43)):
            return 'claimed'
        if self.find_one('chest_locked', frame=frame, box=Box(x - 23, 619, 46, 40)):
            return 'locked'
        return 'unknown'

    def progress(self, frame):
        claimable = None
        if self.claim_button(frame):
            claimable = True
        elif self.find_one('daily_go', frame=frame):
            claimable = False
        return {
            'activity': self.activity(frame),
            'waveplates': self.waveplates(frame),
            'task_claimable': claimable,
            'chests': {level: self.chest_state(frame, level) for level in CHESTS},
        }

    def claim_points(self, before):
        points = before['activity']
        if points is None or points >= 100 or not before['task_claimable']:
            return before
        frame = self.verified_frame('daily')
        button = self.claim_button(frame)
        if not button or self.activity(frame) != points:
            raise RuntimeError('Daily activity changed before collecting points')
        self.click_box(button, after_sleep=0.5)

        def increased():
            frame = self.frame
            if self.page(frame) == 'daily':
                current = self.activity(frame)
                return current is not None and current > points

        # The activity counter rolls after the completed row disappears.
        if not self.wait_until(increased, time_out=6, settle_time=0.5, pre_action=lambda: self.sleep(0.2)):
            raise RuntimeError('Point collection unconfirmed, stopping without retry')
        after = self.progress(self.verified_frame('daily'))
        if after['activity'] is None or after['activity'] <= points:
            raise RuntimeError('Point collection unconfirmed, stopping without retry')
        return after

    def tap_chest(self, milestone, points):
        frame = self.verified_frame('daily')
        target = self.ready_chest(frame, milestone)
        if not target or points is None or milestone > points or self.activity(frame) != points:
            raise RuntimeError('Could not confirm an earned daily chest')
        self.click_box(target, after_sleep=0.5)

    @staticmethod
    def consistent(progress):
        points = progress['activity']
        if points is None:
            return False
        for level, state in progress['chests'].items():
            expected = ('ready', 'claimed') if level <= points else ('locked',)
            if state not in expected:
                return False
        return True

    def collect(self, progress):
        while self.consistent(progress) and progress['task_claimable'] and progress['activity'] < 100:
            progress = self.claim_points(progress)
        for level in CHESTS:
            if not self.consistent(progress):
                break
            if progress['chests'][level] != 'ready':
                continue
            self.tap_chest(level, progress['activity'])
            self.wait_page('reward')
            self.navigate('reward', 'reward_continue', 'daily')
            progress = self.progress(self.verified_frame('daily'))
            if progress['chests'][level] != 'claimed':
                raise RuntimeError('Chest collection unconfirmed, stopping without retry')
        return progress

    def run(self):
        self.report = None
        self.info_clear()
        self.verify_target()
        self.open_daily()
        before = self.progress(self.first_page())
        self.show_progress(before)
        progress = self.collect(before) if self.claim_rewards else before
        if progress['waveplates'] is None:
            progress['waveplates'] = self.find_waveplates()
        self.return_to_world()
        claimed = [level for level in CHESTS if before['chests'][level] != 'claimed'
                   and progress['chests'][level] == 'claimed']
        self.report = dict(progress, initial_activity=before['activity'], collected=claimed)
        self.show_progress(self.report)
        return self.report

    def show_progress(self, progress):
        points = progress['activity']
        initial = progress.get('initial_activity')
        waveplates = progress['waveplates']
        activity = points if points is not None else '?'
        if initial is not None and initial != points:
            activity = f'{initial} → {activity}'
        self.info_set('Daily activity', activity)
        self.info_set('Waveplates used', f'{waveplates}/180' if waveplates is not None else '?')
        if self.claim_rewards:
            collected = progress.get('collected')
            self.info_set('Chests collected this run', '…' if collected is None else collected or '—')
        self.info_set('Task points available', {True: 'Yes', False: 'No', None: '?'}[progress['task_claimable']])
        for state, label in [('ready', 'Available chests'), ('claimed', 'Claimed chests'),
                             ('locked', 'Locked chests'), ('unknown', 'Unrecognized chests')]:
            levels = [level for level, status in progress['chests'].items() if status == state]
            if levels or state != 'unknown':
                self.info_set(label, levels or '—')


class AndroidDailyClaimTask(AndroidDailyTask):
    # Separate cards keep the query read-only across restarts and queued runs.
    claim_rewards = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Collect daily rewards'
        self.description = 'Collect earned activity points and unlocked daily chests, then return to the world.'
