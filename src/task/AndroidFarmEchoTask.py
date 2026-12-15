"""Free Echo farming at Wanji on the Simplified Chinese cloud touch layout."""

from time import monotonic

import cv2
import numpy as np
from ok import Box

from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidAutoCombatTask import (AndroidAutoCombatTask, CombatInputUnconfirmed, CombatStop, boss_visible,
                                           enemy_visible)
from src.task.AndroidDailyTask import AndroidDailyTask


class AndroidFarmEchoTask(AndroidAutoCombatTask):
    # The Wanji death effect can cover the jump control and drop marker
    # beyond the normal five-second target loss window.
    target_loss_seconds = 8
    combat_seconds = 120

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Farm Echo at Wanji'
        self.description = ('Hiyuki, Lucilla and Suisui. Start in the open world with IPC. '
                            'Only absorb free Echoes. No Waveplates.')
        self.default_config = {'Repeat Farm Count': 1, 'Use Liberation': True}
        self.config_description = {'Repeat Farm Count': 'Number of boss defeats (1-20). Drops are not guaranteed.'}

    def travel_button(self, frame):
        if frame is None or not self.find_one('wanji_title', frame=frame):
            return
        if self.bright_control(frame, 'wanji_location'):
            return self.bright_control(frame, 'fast_travel')

    def guide_control(self, frame, name):
        if frame is None or not self.bright_control(frame, 'guide_close'):
            return
        if name == 'materials_tab':
            if self.page(frame) in ('daily', 'weekly'):
                return self.find_one(name, frame=frame)
            return
        if not self.bright_control(frame, 'materials_title'):
            return
        if name == 'boss_tab':
            return self.find_one(name, frame=frame, box=Box(125, 95, 200, 515))
        if name != 'boss_map_pin':
            return
        # Only the map pin on this row is safe. The neighbouring button
        # starts a different challenge and row positions change with events.
        row = self.find_one('wanji_row', frame=frame, box=Box(475, 145, 255, 490))
        if row:
            return self.bright_control(frame, 'boss_map_pin', Box(1060, row.y, 49, row.height))

    def travel(self):
        frame = self.prepare_touch()
        if enemy_visible(frame, in_combat=True):
            raise CombatStop('Unknown', 'Cannot travel during combat')
        self.get_task_by_class(AndroidDailyTask).open_daily()
        for name in ('materials_tab', 'boss_tab', 'boss_map_pin', 'fast_travel'):
            until = monotonic() + 6
            while monotonic() < until:
                frame = self.observe()
                button = self.travel_button(frame) if name == 'fast_travel' else self.guide_control(frame, name)
                if button:
                    self.click_box(button, after_sleep=0.8)
                    break
                self.sleep(0.2)
            else:
                raise RuntimeError(f'Wanji navigation not confirmed: {name}')
        until = monotonic() + 30
        while monotonic() < until:
            frame = self.guarded_frame()
            if self.ready(frame) and self.find_one('wanji_minimap', frame=frame, threshold=0.76):
                return
            self.sleep(0.4)
        raise RuntimeError('Wanji arrival not confirmed')

    def move(self, touch, dx, dy, duration):
        self.verify_target()
        with touch.finger(1, 202, 544) as drag:
            for step in range(1, 6):
                touch.hold(0.02)
                drag(202 + dx * step / 5, 544 + dy * step / 5)
            touch.hold(duration)
        self.sleep(0.32)

    def turn(self, touch, delta):
        self.verify_target()
        with touch.finger(1, 750, 370) as drag:
            for step in range(1, 11):
                touch.hold(0.018)
                drag(750 + delta * step / 10, 370)
        self.sleep(0.45)

    def approach(self, touch):
        until = monotonic() + 165
        seen = False
        while monotonic() < until:
            frame = self.combat_frame()
            if boss_visible(frame):
                return
            target = self.find_one('wanji_boss', frame=frame, box=Box(440, 110, 400, 210), threshold=0.65)
            if target and seen:
                break
            seen = bool(target)
            self.sleep(0.4 if seen else 1)
        else:
            raise CombatStop('No encounter', 'Boss did not respawn')
        # Travel faces the centre of the platform. Stop walking as soon
        # as aggro is visible, even if the boss has moved out of view.
        stalled = 0
        for _ in range(6):
            before = frame
            self.move(touch, 0, -70, 0.55)
            frame = self.combat_frame()
            if boss_visible(frame):
                return
            stalled = stalled + 1 if scene_unchanged(before, frame) else 0
            if stalled >= 2:
                raise CombatStop('No encounter', 'Movement blocked')
        # The boss can move sideways during the approach. Recheck both
        # sides from here rather than running past the platform.
        for delta in (-135, 270, -135):
            self.turn(touch, delta)
            if boss_visible(self.combat_frame()):
                return
        raise CombatStop('No encounter', 'No stable enemy health bar')

    def action_frame(self, active, deadline, practice, entering=False, *, switching=False):
        state = super().action_frame(active, deadline, practice, entering, switching=switching)
        if entering and state and not boss_visible(state[0]):
            raise CombatStop('No encounter', 'No stable enemy health bar')
        return state

    def use_button(self, touch, button, active, *, heavy=False, before=None, deadline=None, in_combo=False):
        try:
            return super().use_button(touch, button, active, heavy=heavy, before=before, deadline=deadline,
                                      in_combo=in_combo)
        except CombatInputUnconfirmed:
            # Only the regular rotation can end early and switch away.
            # A transformation loop would immediately repeat the same hold.
            if before is None or deadline is None or self.skipped_inputs >= 2:
                raise
            for _ in range(2):
                self.sleep(0.15)
                frame = self.guarded_frame()
                if not self.ready(frame) or self.team(frame)[0] != active:
                    raise
                if monotonic() >= deadline or not boss_visible(frame, in_combat=True):
                    raise
            self.skipped_inputs += 1
            self.log_info(f'{active} input unconfirmed at {button}, ending rotation without retry')
            return False

    def absorb_button(self, frame):
        return self.bright_control(frame, 'absorb', Box(800, 160, 285, 325))

    def loot_frame(self):
        frame = self.combat_frame()
        if enemy_visible(frame, in_combat=True):
            raise CombatStop('Unknown', 'Enemy returned during pickup')
        return frame

    def collect(self, touch):
        self.sleep(1.5)
        previous = None
        stalled = 0
        for _ in range(14):
            frame = self.loot_frame()
            button = self.absorb_button(frame)
            if button:
                self.sleep(0.25)
                current = self.absorb_button(self.loot_frame())
                if not current or abs(current.y - button.y) > 5 or abs(current.x - button.x) > 5:
                    previous = None
                    continue
                self.click_box(current, after_sleep=0.25)
                return self.confirm_absorption()
            stalled = stalled + 1 if previous is not None and scene_unchanged(previous, frame) else 0
            if stalled >= 2:
                raise CombatStop('Unknown', 'Movement blocked')
            previous = frame
            x = echo_direction(frame)
            if x is None:
                self.turn(touch, -225)
            elif abs(x - 640) > 190:
                self.turn(touch, 85 if x > 640 else -85)
            else:
                self.move(touch, (x - 640) / 6, -70, 0.38)
        return False

    def confirm_absorption(self):
        for _ in range(15):
            frame = self.guarded_frame()
            if self.ready(frame) and not self.absorb_button(frame):
                labels = self.ocr(frame=frame, box=Box(30, 330, 330, 96))
                if any('万' in label.name and '朽躯' in label.name for label in labels):
                    return True
            self.sleep(0.2)
        raise CombatStop('Unknown', 'Absorption unconfirmed')

    def encounter(self, touch):
        self.engaged_at = self.last_boss_highlights = None
        self.skipped_inputs = 0
        self.boss_fight = False
        self.previous_drops.clear()
        self.travel()
        self.approach(touch)
        try:
            outcome, reason = self.fight(touch, False)
        except CombatStop as stop:
            if stop.outcome != 'Victory':
                raise
            if not self.boss_fight or str(stop) not in ('Boss reward appeared', 'Echo appeared'):
                raise CombatStop('Unknown', 'Unexpected combat result') from stop
        else:
            raise CombatStop(outcome, reason)
        self.info_add('Boss defeats')
        if self.collect(touch):
            self.info_add('Echoes absorbed')
        else:
            self.info_add('No Echo found')

    def farm(self, touch, count):
        while self.info['Boss defeats'] < count:
            try:
                self.encounter(touch)
            except (CombatInputUnconfirmed, CombatStop) as error:
                # Only retry an interrupted fight or approach, never an
                # uncertain pickup. A fresh trip resets aggro and facing.
                can_retry = isinstance(error, CombatInputUnconfirmed) or error.outcome in (
                    'No encounter', 'Disengaged', 'Timeout')
                low_hp = isinstance(error, CombatStop) and error.outcome == 'Low HP'
                if not can_retry and not low_hp:
                    raise
                self.log_warning(str(error))
                self.info_add('Failed attempts')
                self.return_to_nexus()
                if low_hp or self.info['Failed attempts'] >= 2:
                    raise
            else:
                # The next spawn can attack an unattended team even after
                # the last requested pickup.
                self.return_to_nexus()

    def return_to_nexus(self):
        # Never enter the revive flow or tap a reserve from the farm loop.
        for _ in range(12):
            frame = self.observe()
            # A nearby Echo can wash out the terminal icon. The combat HUD
            # still requires two controls and both reserve portraits.
            if self.ready(frame) and self.bright_control(frame, 'world_jump', threshold=0.75):
                self.travel_to_nexus()
                return
            self.sleep(0.25)
        raise CombatStop('Unknown', 'Cannot confirm retreat')

    def run(self):
        self.report = self.last_frame = None
        self.info_clear()
        for key in ('Boss defeats', 'Echoes absorbed', 'No Echo found', 'Failed attempts'):
            self.info_set(key, 0)
        outcome, reason = 'Unknown', 'Combat interrupted'
        try:
            count = self.config.get('Repeat Farm Count', 1)
            if type(count) is not int or not 1 <= count <= 20:
                raise ValueError('Repeat Farm Count must be between 1 and 20')
            self.farm(MuMuTouch(self.executor), count)
            outcome, reason = 'Victory', 'Farm count reached'
        except CombatStop as stop:
            outcome, reason = stop.outcome, str(stop)
        except Exception as error:
            reason = str(error) or type(error).__name__
            raise
        finally:
            self.info_set('Combat result', outcome)
            self.info_set('End reason', reason)
            self.report = dict(self.info)
            if self.last_frame is not None:
                self.screenshot('wanji_' + outcome.replace(' ', '_'), frame=self.last_frame)
            self.last_frame = self.last_boss_highlights = None
        return self.report


def scene_unchanged(before, after):
    # Avoid the character's idle animation and the animated touch controls.
    floor = np.s_[380:545:4, 290:500:4]
    return cv2.absdiff(before[floor], after[floor]).mean() < 4


def echo_direction(frame):
    # Golden facets on the dropped shell form broad clusters on either
    # side of the dark core. Keep the HUD and player health out of the mask.
    b, g, r = cv2.split(frame[95:385, 190:1260].astype(np.int16))
    gold = (r > 220) & (b > 95) & (g - b > 16) & (g - b < 80) & (r - g > 8) & (r - g < 55)
    _, xs = np.nonzero(gold)
    if len(xs) >= 800:
        return int(np.median(xs)) + 190
