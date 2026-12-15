"""One short control check for the default 1280x720 cloud touch layout."""

import cv2
import numpy as np

from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidTask import AndroidTask

JUMP = (1133, 508)
SKILL = (912, 637)
TEAM_Y = (186, 278)


def pressed(frame, center, radius):
    # A gold ring surrounds a button while a finger is down, even before
    # the animation starts. Sample its circumference, away from the icon.
    angle = np.arange(48) * (2 * np.pi / 48)
    x = np.rint(center[0] + radius * np.cos(angle)).astype(int)
    y = np.rint(center[1] + radius * np.sin(angle)).astype(int)
    blue, green, red = frame[y, x].astype(int).T
    gold = (red > 220) & (green > 205) & (red - blue > 27)
    return gold.mean() > 0.65


def skill_cooldown(frame, center=SKILL):
    # The decimal point moves right for a two-digit cooldown. Match the
    # white dot and its dark outline rather than a specific character icon.
    x, y = center
    # The decimal can shift a pixel vertically as the touch HUD animates.
    digits = frame[y + 5:y + 12, x - 3:x + 13].min(axis=2)
    for offset in (2, 3, 9, 10):
        for row in (0, 1):
            dot = digits[row:row + 3, offset:offset + 3]
            below = digits[row + 4:row + 6, offset:offset + 3]
            # The translucent echo icon can brighten the bottom outline.
            sides = digits[row:row + 3, [offset - 2, offset + 4]]
            if dot.mean() > 225 and below.mean() < 155 and sides.mean() < 135:
                return True
    return False


def team_visible(frame):
    for y in TEAM_Y:
        bar = frame[y + 27:y + 34, 1146:1199].mean(axis=(1, 2))
        if bar[2:4].mean() < 130 or bar[2:4].mean() - bar[5:].mean() < 70:
            return False
    return True


def portraits(frame):
    return [frame[y - 20:y + 24, 1154:1195].copy() for y in TEAM_Y]


def same_portrait(first, second):
    return cv2.absdiff(first, second).mean() < 15


def return_slot(before, after):
    # The game hides the active character and can reorder both portraits.
    # Only the untouched teammate should remain in the list.
    if any(same_portrait(before[0], icon) for icon in after):
        return None
    kept = [i for i, icon in enumerate(after) if same_portrait(before[1], icon)]
    if len(kept) == 1:
        return 1 - kept[0]


class AndroidCombatBase(AndroidTask):
    layout_attempts = 1

    def ready(self, frame):
        return (frame is not None and self.page(frame) == 'world'
                and self.find_one('world_jump', frame=frame) is not None)

    def combat_frame(self):
        for attempt in range(self.layout_attempts):
            if attempt:
                self.sleep(0.1)
            self.verify_target()
            frame = self.next_frame()
            if self.ready(frame):
                return frame
        raise RuntimeError('Expected the default combat touch layout')

    def wait_for_touch(self, touch, confirmed, message):
        # Cloud frames can lag input. Sample the same press without sending
        # another down or waiting on the executor while a finger is held.
        for delay in (0.1, 0.04, 0.04, 0.04, 0.04):
            touch.hold(delay)
            frame = touch.capture.get_frame()
            if frame is None:
                continue
            if not self.ready(frame):
                break
            if confirmed(frame):
                return
        raise RuntimeError(message)


class AndroidCombatTask(AndroidCombatBase):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Test combat controls'
        self.description = ('IPC and touch layout only. In an open area, move forward, jump, cast a skill, '
                            'switch and switch back.')

    def ready(self, frame):
        return super().ready(frame) and team_visible(frame)

    def move_and_jump(self, touch):
        def forward(frame):
            return self.find_one('stick_forward', frame=frame) is not None

        with touch.finger(1, 202, 544) as drag:
            for step in range(1, 6):
                touch.hold(0.02)
                drag(202, 544 - step * 14)
            self.wait_for_touch(touch, forward, 'Forward joystick not confirmed')
            with touch.finger(2, *JUMP):
                self.wait_for_touch(touch, lambda f: forward(f) and pressed(f, JUMP, 46),
                                    'Simultaneous jump and forward movement unconfirmed')
        self.info_set('Forward movement and jump', 'Yes')
        self.sleep(1.5)

    def cast_skill(self, touch):
        if skill_cooldown(self.combat_frame()):
            raise RuntimeError('Resonance skill is on cooldown')
        with touch.finger(1, *SKILL):
            self.wait_for_touch(touch, lambda f: pressed(f, SKILL, 38) or skill_cooldown(f),
                                'Skill touch unconfirmed, stopping without retry')

        def cooling():
            current = self.frame
            return self.ready(current) and skill_cooldown(current)

        if not self.wait_until(cooling, time_out=3, pre_action=lambda: self.sleep(0.1), settle_time=0.1):
            raise RuntimeError('Skill cooldown unconfirmed, stopping without retry')
        self.info_set('Resonance skill cast', 'Yes')

    def switch(self, touch, slot):
        with touch.finger(1, 1173, TEAM_Y[slot]):
            touch.hold(0.08)
        # Both the old and new portraits are obscured by a one-second timer.
        self.sleep(1.35)
        return portraits(self.combat_frame())

    def switch_and_restore(self, touch):
        before = portraits(self.combat_frame())
        after = self.switch(touch, 0)
        slot = return_slot(before, after)
        if slot is None:
            raise RuntimeError('Cannot identify original character, stopping without retry')
        self.info_set('Character switched', 'Yes')
        restored = self.switch(touch, slot)
        if not all(same_portrait(a, b) for a, b in zip(before, restored)):
            raise RuntimeError('Original character not confirmed')
        self.info_set('Original character restored', 'Yes')

    def run(self):
        self.report = None
        self.info_clear()
        frame = self.combat_frame()
        if skill_cooldown(frame):
            raise RuntimeError('Wait for resonance skill cooldown before starting')
        touch = MuMuTouch(self.executor)
        self.move_and_jump(touch)
        self.cast_skill(touch)
        self.sleep(3)
        self.switch_and_restore(touch)
        self.report = dict(self.info)
        return self.report
