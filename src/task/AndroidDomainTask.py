"""Waveplate challenges on the Simplified Chinese cloud touch layout."""

import re
from time import monotonic

import numpy as np
from ok import Box

from src.combat.AndroidTeam import add_team_settings
from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidAutoCombatTask import (AndroidFarmCombatTask, CombatInputUnconfirmed, CombatLayoutUnconfirmed,
                                            CombatStop, enemy_visible)
from src.task.AndroidDailyTask import AndroidDailyTask, enlarge_digits
from src.task.AndroidTask import read_number

SIMULATION = '模拟领域'
FORGERY = '凝素领域'
TACET = '无音清剿'
TARGETS = {
    'Shell Credit': (SIMULATION, '贝币'),
    'Resonator EXP': (SIMULATION, '共鸣促剂'),
    'Weapon EXP': (SIMULATION, '能源核心'),
    '陨翼云渊': (FORGERY, '陨翼云渊'),
    '静灭云渊': (FORGERY, '静灭云渊'),
    '裂斩云渊': (FORGERY, '裂斩云渊'),
    '碎蚀云渊': (FORGERY, '碎蚀云渊'),
    '玄幽东岳无音区': (TACET, '玄幽东岳无音区'),
}


def single_cost(category):
    return 60 if category == TACET else 40


def claim_cost(current, budget, once, double):
    available = min(current, budget)
    if available < once:
        return 0
    return once * 2 if double and available >= once * 2 else once


def beacon_x(frame):
    # On restart the tracker is hidden and the camera still faces the
    # last reward. Look for the vertical white beam below the rotating star.
    brightness = frame[125:340, 90:1100].min(axis=2)
    # The red lighting in Forgery tints even the centre of the beam.
    for threshold in (231, 205):
        columns = np.flatnonzero((brightness > threshold).sum(axis=0) >= 70)
        if len(columns) >= 3 and columns[-1] - columns[0] < 100:
            return int(np.median(columns)) + 90


class AndroidDomainTask(AndroidFarmCombatTask):
    combat_seconds = 180
    target_loss_seconds = 8

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Waveplate challenges'
        self.description = ('Use Hiyuki, Lucilla, Suisui (1 → 3 → 2) or Hiyuki, Verina, Suisui (1 → 2 → 3). '
                            'IPC only. A zero budget only checks Waveplates. Never refill.')
        self.default_config = {'Material Selection': 'Shell Credit', 'Waveplate budget': 0,
                               'Double claim': True, 'Use Liberation': True}
        self.config_type['Material Selection'] = {'type': 'drop_down', 'options': list(TARGETS)}
        self.config_description = {'Waveplate budget': 'Current Waveplates only (0-480 per run).'}
        add_team_settings(self)

    def labels(self, frame, area):
        boxes = self.ocr(frame=frame, box=Box(*area), threshold=0.85, frame_processor=enlarge_digits)
        # OCR returns coordinates relative to the enlarged crop plus its original origin.
        x, y = area[:2]
        return [Box(x + (b.x - x) // 3, y + (b.y - y) // 3, b.width // 3, b.height // 3, name=b.name)
                for b in boxes]

    def label(self, frame, area, text):
        # OCR alternates between the two middle dots in 影造圆庭·凝率.
        matches = [b for b in self.labels(frame, area) if b.name.strip().replace('・', '·') == text]
        if len(matches) == 1:
            return matches[0]

    def materials(self, frame):
        return (frame is not None and self.bright_control(frame, 'materials_title')
                and self.bright_control(frame, 'guide_close'))

    def balance(self, frame):
        if self.materials(frame):
            return self.read_counters(frame, 0)

    def read_counters(self, frame, offset):
        current = read_number(self.labels(frame, (857 + offset, 30, 115, 29)), r'([0-9]{1,3})/240')
        reserve_area = (670 + offset, 30, 106, 29)
        boxes = self.labels(frame, reserve_area)
        # A lone 1 can be too narrow for text detection. Never replace conflicting readings.
        if not boxes:
            boxes = self.ocr(frame=frame, box=Box(*reserve_area), threshold=0.85,
                             frame_processor=lambda image: enlarge_digits(image, scale=6))
        reserve = read_number(boxes, r'([0-9]{1,3})')
        if current is not None and reserve is not None:
            return current, reserve

    def wait_screen(self, detect, timeout=8, *, stable=False, required=True):
        end = monotonic() + timeout
        previous = None
        while monotonic() < end:
            frame = self.observe()
            value = detect(frame) if frame is not None else None
            if value and (not stable or value == previous):
                return value
            previous = value
            self.sleep(0.2)
        if required:
            raise RuntimeError(f'Domain screen unconfirmed: {detect.__name__}')

    def open_materials(self):
        frame = self.prepare_touch()
        if self.page(frame) != 'world' or enemy_visible(frame, in_combat=True):
            raise CombatStop('Unknown', 'Start in the open world outside combat')
        self.get_task_by_class(AndroidDailyTask).open_daily()
        frame = self.verified_frame('daily')
        self.click_box(self.find_one('materials_tab', frame=frame), raise_if_not_found=True, after_sleep=0.8)
        current, reserve = self.wait_screen(self.balance, stable=True)
        self.info_set('current_stamina', current)
        self.info_set('back_up_stamina', reserve)
        return current

    def direct_challenge(self, frame):
        if not self.materials(frame):
            return
        # The first three rows repeat under other regions. Only the direct
        # challenge on the same row is allowed, never the adjacent map pin.
        rows = self.labels(frame, (575, 155, 220, 475))
        for row in rows:
            if row.name != self.title:
                continue
            button = self.find_one('domain_direct', frame=frame, box=Box(1100, row.y + 10, 128, 53))
            if button:
                return button

    def solo_button(self, frame):
        if self.find_one('domain_40', frame=frame) and self.label(frame, (798, 88, 355, 48), self.title):
            return self.label(frame, (1021, 633, 220, 45), '单人挑战')

    def team_button(self, frame):
        # The party screen keeps the formation order even when combat skips
        # from slot 1 to 3. Animated portraits and nameplates must agree.
        for x, member in zip((210, 585, 960), self.lineup.slots, strict=True):
            if not self.find_one('domain_' + member, frame=frame, box=Box(x, 535, 245, 55)):
                return
            if not self.find_one('domain_face_' + member, frame=frame, box=Box(x, 110, 245, 210)):
                return
        if self.label(frame, (148, 60, 350, 40), self.title):
            return self.label(frame, (979, 637, 230, 42), '开启挑战')

    def enter(self):
        def tab(frame):
            if self.materials(frame):
                return self.label(frame, (178, 100, 220, 540), self.category)

        self.click_box(self.wait_screen(tab), after_sleep=0.8)
        self.click_box(self.wait_screen(self.direct_challenge), after_sleep=1)
        if self.category != TACET:
            self.click_box(self.wait_screen(self.solo_button), after_sleep=2)
        else:
            self.title = '影造圆庭·凝率'
        self.click_box(self.wait_screen(self.team_button), after_sleep=1)

    def target_visible(self, frame, *, in_combat):
        # Scattered enemies and gaps between waves leave no HP bar on
        # screen. On restart even the abandon control can disappear.
        # The last Tacet enemy can overlap the clock. A weak icon match
        # requires an actual countdown, including during a switch retry.
        clock = self.find_one('domain_clock', frame=frame, threshold=0.58)
        if clock:
            if clock.confidence >= 0.72 and self.find_one('domain_abandon', frame=frame, threshold=0.65):
                return True
            if any(re.fullmatch(r'\d\d:[0-5]\d:\d\d', b.name) for b in self.labels(frame, (603, 85, 107, 33))):
                return True
        return super().target_visible(frame, in_combat=in_combat)

    def drops(self, frame):
        # A world Echo prompt cannot establish a domain clear.
        return set()

    def start_button(self, frame):
        return self.bright_control(frame, 'domain_start', Box(810, 200, 270, 215), threshold=0.78)

    def touch_hud(self, frame):
        if super().touch_hud(frame):
            return True
        # Inside a domain the exit replaces the terminal. Sprint can
        # disappear for the entire switch animation after a knockback.
        if frame is None or frame.shape != (720, 1280, 3):
            return False
        return bool(self.bright_control(frame, 'world_jump', threshold=0.75)
                    and self.bright_control(frame, 'domain_exit', threshold=0.6))

    def inside_domain(self, frame):
        return self.ready(frame) and self.bright_control(frame, 'domain_exit', threshold=0.6) is not None

    def retreat(self, touch=None):
        # Leaving the team idle in a timed challenge can cause a wipe.
        # This recovery is only allowed before interacting with the reward.
        for _ in range(10):
            frame = self.observe()
            if self.touch_hud(frame) and self.find_one('domain_clock', frame=frame, threshold=0.7):
                door = self.bright_control(frame, 'domain_exit', threshold=0.6)
                if door:
                    break
            self.sleep(0.15)
        else:
            self.info_set('Retreat', 'Timed domain exit unconfirmed, take over manually')
            return
        if touch is not None:
            touch.check()
        self.verify_target()
        self.click_box(door, after_sleep=1)
        frame = self.observe()
        if frame is None or not self.label(frame, (410, 305, 460, 85), '确认离开'):
            self.info_set('Retreat', 'Leave dialog unconfirmed, take over manually')
            return
        button = self.label(frame, (722, 421, 250, 62), '确认')
        if not button:
            self.info_set('Retreat', 'Leave button unconfirmed, take over manually')
            return
        if touch is not None:
            touch.check()
        self.verify_target()
        self.click_box(button, raise_if_not_found=True, after_sleep=2)

        def outside_domain(frame):
            # A timed challenge can also match the open-world terminal icon.
            return self.in_world(frame) and not self.find_one('domain_clock', frame=frame, threshold=0.7)

        if self.wait_screen(outside_domain, timeout=60, stable=True, required=False):
            self.info_set('Retreat', 'Returned to open world')
        else:
            self.info_set('Retreat', 'Return to open world unconfirmed, take over manually')

    def approach_start(self, touch):
        for _ in range(20):
            frame = self.combat_frame()
            button = self.start_button(frame)
            if button:
                self.click_box(button, after_sleep=1)
                return
            if not self.inside_domain(frame) or self.target_visible(frame, in_combat=False):
                raise RuntimeError('Expected an idle domain')
            if self.label(frame, (60, 188, 180, 47), '开启挑战'):
                self.move(touch, 0, -70, 0.27)
                continue
            x = beacon_x(frame)
            if x is None:
                self.turn(touch, -115)
            elif abs(x - 640) > 175:
                # A diagonal run can pass the beam before the prompt
                # appears. Centre it first when restarting off-axis.
                self.turn(touch, 75 if x > 640 else -75)
            else:
                self.move(touch, (x - 640) / 9, -70, 0.36)
        raise RuntimeError('Start prompt not found')

    def begin_round(self, touch):
        self.reset_encounter()
        self.wait_screen(self.inside_domain, timeout=55)
        self.sleep(1)
        if self.category != TACET:
            self.approach_start(touch)
        try:
            outcome, reason = self.fight(touch, False)
        except CombatStop as stop:
            if stop.outcome not in ('Disengaged', 'Victory'):
                raise
            return
        raise CombatStop(outcome, reason)

    def reward_prompt(self, frame):
        return self.label(frame, (855, 274, 195, 70), '领取奖励')

    def find_reward(self, touch):
        # Continuous challenges hide the tracker after a restart. Require
        # a chest or the reward objective after the countdown disappears.
        area = Box(170, 80, 940, 520)
        for attempt in range(15):
            frame = self.combat_frame()
            # After disengagement, red scenery in the Forgery arena can
            # resemble the few pixels of HP accepted during combat.
            if self.find_one('domain_clock', frame=frame, threshold=0.65) or enemy_visible(frame):
                raise RuntimeError('Challenge still active')
            marker = self.find_one('boss_drop', frame=frame, box=area, threshold=0.65)
            if not attempt and not marker and not self.label(frame, (60, 188, 180, 47), '领取奖励'):
                raise RuntimeError('Reward objective not confirmed')
            if self.reward_prompt(frame):
                self.sleep(0.2)
                button = self.reward_prompt(self.combat_frame())
                self.click_box(button, raise_if_not_found=True, after_sleep=0.8)
                return
            if not marker:
                self.turn(touch, -120)
                continue
            dx = marker.x + marker.width / 2 - 640
            # Edge arrows point off camera, including directly behind us.
            if marker.y > 475:
                self.turn(touch, -350)
            elif abs(dx) > 300:
                self.turn(touch, 125 if dx > 0 else -125)
            else:
                self.move(touch, dx / 9, -70, 0.55)
        raise RuntimeError('Reward prompt not found')

    def reward_dialog(self, frame):
        if not self.label(frame, (292, 211, 135, 45), '领取奖励'):
            return
        if not self.label(frame, (401, 432, 124, 40), '单倍领取'):
            return
        if not self.label(frame, (818, 430, 110, 42), '双倍领取'):
            return
        single = read_number(self.labels(frame, (350, 431, 49, 43)), r'([0-9]{2})')
        double_boxes = self.labels(frame, (756, 432, 50, 40))
        # Extra padding can recover a missed price, but must never override a conflicting reading.
        if not double_boxes:
            double_boxes = self.labels(frame, (749, 428, 64, 47))
        if len(double_boxes) != 1:
            return
        double = read_number(double_boxes, r'([1-9][0-9]{1,2})')
        if single == self.once and double == 2 * self.once:
            return self.read_counters(frame, 64)

    def settlement(self, frame):
        if not self.label(frame, (520, 166, 226, 80), '挑战成功'):
            return
        remaining = read_number(self.labels(frame, (737, 643, 126, 35)), r'剩余([0-9]{1,3})')
        if remaining is not None:
            return (remaining,)

    def claim(self, current, budget, double):
        before, reserve = self.wait_screen(self.reward_dialog, stable=True)
        if reserve != self.info['back_up_stamina'] or not current <= before <= current + 2:
            raise RuntimeError('Unexpected Waveplate balance')
        cost = claim_cost(before, budget, self.once, double)
        if not cost:
            raise RuntimeError('Insufficient Waveplates')
        # Once tapped the debit is uncertain until the receipt arrives.
        # Never retry, dismiss an intervening prompt or confirm a refill.
        self.verify_target()
        self.info_set('Pending Waveplates', cost)
        self.click(465 if cost == self.once else 875, 452, after_sleep=2)
        remaining, = self.wait_screen(self.settlement, timeout=15, stable=True)
        # A regeneration tick can land between the dialog and the receipt.
        if before - remaining not in (cost, cost - 1):
            raise RuntimeError('Waveplate debit unconfirmed')
        self.info_set('Pending Waveplates', 0)
        self.info_set('Waveplates used', self.info['Waveplates used'] + cost)
        self.info_set('current_stamina', remaining)
        return remaining

    def finish_round(self, again):
        frame = self.observe()
        if frame is None or self.settlement(frame) != (self.info['current_stamina'],):
            raise RuntimeError('Settlement changed')
        if again:
            button = self.label(frame, (689, 578, 248, 63), '重新挑战')
        else:
            button = self.label(frame, (349, 579, 242, 66), '退出副本')
        self.click_box(button, raise_if_not_found=True, after_sleep=2)
        if not again:
            self.wait_screen(self.in_world, timeout=60, stable=True)

    def in_world(self, frame):
        return self.page(frame) == 'world' and self.ready(frame)

    def farm(self, touch, current, budget, double):
        while True:
            try:
                self.begin_round(touch)
                self.find_reward(touch)
            except (CombatInputUnconfirmed, CombatLayoutUnconfirmed, CombatStop) as error:
                can_retreat = (not isinstance(error, CombatStop)
                               or error.outcome in ('Low HP', 'Timeout', 'No encounter'))
                if can_retreat and not self.info.get('Pending Waveplates'):
                    # Preserve the initiating error even if target or input checks abort recovery.
                    self.info_set('Combat interruption', str(error))
                    self.retreat(touch)
                raise
            current = self.claim(current, budget - self.info['Waveplates used'], double)
            remaining = budget - self.info['Waveplates used']
            again = min(remaining, current) >= self.once
            self.finish_round(again)
            if not again:
                if remaining >= self.once:
                    self.info_set('End reason', 'not enough stamina')
                return

    def run(self, *, settings=None, team=None):
        if settings is None:
            settings = self.config
        self.report = self.last_frame = self.engaged_at = None
        self.info_clear()
        self.info_set('Waveplates used', 0)
        try:
            budget = settings.get('Waveplate budget', 0)
            double = settings.get('Double claim', True)
            if type(budget) is not int or not 0 <= budget <= 480 or type(double) is not bool:
                raise ValueError('Invalid Waveplate settings')
            self.category, self.title = TARGETS[settings.get('Material Selection', 'Shell Credit')]
            self.once = single_cost(self.category)
            with self.use_team(team):
                touch = MuMuTouch(self.executor)
                current = self.open_materials()
                if claim_cost(current, budget, self.once, double):
                    self.enter()
                    self.farm(touch, current, budget, double)
                else:
                    if budget >= self.once:
                        self.info_set('End reason', 'not enough stamina')
                    self.close_materials()
        except Exception as error:
            self.info_set('End reason', str(error))
            raise
        finally:
            self.report = dict(self.info)
            self.last_frame = None
        return self.report

    def close_materials(self):
        frame = self.observe()
        if not self.materials(frame):
            raise RuntimeError('Materials guide changed')
        self.click_box(self.bright_control(frame, 'guide_close'), after_sleep=0.5)
        if self.wait_page('terminal', 'world') == 'terminal':
            self.navigate('terminal', 'terminal_close', 'world')
