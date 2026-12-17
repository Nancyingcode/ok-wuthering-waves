"""MuMu CN daily activity. The PC task's startup hooks and combat flow do not apply."""

import cv2
import numpy as np
from ok import Box

from src.task.AndroidTask import AndroidTask, read_number

CHESTS = {20: 502, 40: 673, 60: 843, 80: 1014, 100: 1184}


def enlarge_digits(image, scale=3):
    return cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)


class AndroidDailyTask(AndroidTask):
    claim_rewards = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Check daily activity'
        self.description = 'Read activity, Waveplates and chest status without collecting rewards.'

    def open_daily(self):
        page = self.wait_page('world', 'terminal', 'weekly', 'daily')
        if page == 'world':
            frame = self.verified_frame('world')
            if self.find_one('world_guide', frame=frame):
                page = self.navigate('world', 'world_guide', 'daily', 'weekly')
            else:
                page = self.open_terminal()
        if page == 'terminal':
            page = self.navigate('terminal', 'terminal_guide', 'daily', 'weekly')
        if page == 'weekly':
            tab = self.guide_tab('daily_inactive', self.verified_frame('weekly'))
            self.click_box(tab, raise_if_not_found=True, after_sleep=0.3)
            self.wait_page('daily')

    def return_to_world(self):
        self.close_menu('daily', 'guide_close')

    def activity(self, frame):
        # The last chest unlocks at 100 but the counter can go past it.
        boxes = self.ocr(frame=frame, box=Box(243, 600, 89, 35), threshold=0.85, frame_processor=enlarge_digits)
        return read_number(boxes, r'([0-9]{1,3})')

    def waveplates(self, frame):
        boxes = self.ocr(frame=frame, box=Box(280, 139, 340, 432), threshold=0.85)
        return read_number(boxes, r'([0-9]{1,3})/180', 180)

    @staticmethod
    def scroll_thumb(frame):
        # After leaving controller mode the four-pixel track can sit two pixels further left.
        for x in (1246, 1244):
            track = frame[137:577, x:x + 4]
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

    def first_task_button(self, frame):
        # A lower row can occupy the same coordinates after scrolling.
        if self.page(frame) != 'daily':
            return None
        thumb = self.scroll_thumb(frame)
        if not thumb or thumb[0] > 5:
            return None
        if go := self.find_one('daily_go', frame=frame):
            return go
        button = self.find_one('daily_claim', frame=frame, threshold=0.93)
        if not button:
            # Half resolution suppresses cloud rendering differences in the small glyphs.
            # Require the exact label as well, since downsampling loses stroke detail.
            row = Box(1095, 163, 64, 30)
            button = self.find_one('daily_claim', frame=frame, box=row, threshold=0.93, target_height=360)
            if not button:
                return None
            labels = self.ocr(frame=frame, box=row, threshold=0.93, frame_processor=enlarge_digits)
            if [label.name for label in labels] != ['领取']:
                return None
        blue, green, red = button.crop_frame(frame).mean(axis=(0, 1))
        if min(red, green) > 190 and green - blue > 25:
            return button

    def claim_button(self, frame):
        button = self.first_task_button(frame)
        if button and button.name == 'daily_claim':
            return button

    def ready_chest(self, frame, milestone):
        x = CHESTS[milestone]
        # The 40/80 dots render between pixels on the cloud stream. Still
        # require the separate gold chest before accepting either marker.
        dot = self.find_one('chest_dot', frame=frame, box=Box(x + 10, 600, 26, 26), threshold=0.80)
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
        button = self.first_task_button(frame)
        claimable = None if button is None else button.name == 'daily_claim'
        return {
            'activity': self.activity(frame),
            'waveplates': self.waveplates(frame),
            'task_claimable': claimable,
            'chests': {level: self.chest_state(frame, level) for level in CHESTS},
        }

    def claim_points(self, before):
        points = before['activity']
        if points is None or points >= 100 or before['task_claimable'] is not True:
            return before
        frame = self.verified_frame('daily')
        button = self.claim_button(frame)
        if not button:
            self.stop_unconfirmed_task()
        if self.activity(frame) != points:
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

    def stop_unconfirmed_task(self):
        reason = 'Cannot confirm whether the first daily task is claimable'
        self.info_set('End reason', reason)
        raise RuntimeError(reason)

    def require_task_state(self, progress):
        # Once all milestones are reached the first row no longer affects collection.
        points = progress['activity']
        if points is not None and points >= 100:
            return
        if progress['task_claimable'] is None:
            self.stop_unconfirmed_task()

    def collect(self, progress):
        while self.consistent(progress) and progress['task_claimable'] is True and progress['activity'] < 100:
            progress = self.claim_points(progress)
        self.require_task_state(progress)
        for level in CHESTS:
            if not self.consistent(progress):
                break
            if progress['chests'][level] != 'ready':
                continue
            self.tap_chest(level, progress['activity'])
            self.dismiss_reward('daily')
            progress = self.progress(self.verified_frame('daily'))
            if progress['chests'][level] != 'claimed':
                raise RuntimeError('Chest collection unconfirmed, stopping without retry')
            self.require_task_state(progress)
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
