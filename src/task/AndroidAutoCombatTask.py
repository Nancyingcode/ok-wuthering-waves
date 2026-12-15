"""One encounter or one practice rotation on the cloud touch HUD."""

from time import monotonic

import cv2
import numpy as np
from ok import Box

from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidCombatTask import AndroidCombatBase, SKILL, TEAM_Y, pressed, skill_cooldown

ATTACK = (1025, 566)
ECHO = (912, 513)
LIBERATION = (829, 574)
NEXT_MEMBER = {'hiyuki': 'suisui', 'suisui': 'lucilla', 'lucilla': 'hiyuki'}
NORMAL_ATTACKS = {'suisui': 2, 'lucilla': 2, 'hiyuki': 6}


def boss_status_visible(frame):
    # The symbol changes with the boss phase, but stays white on a dark disc.
    icon = frame[30:52, 399:421]
    return np.mean(icon.min(axis=2) > 200) > 0.15 and np.mean(icon.max(axis=2) < 100) > 0.25


def boss_visible(frame, *, in_combat=False):
    # The orange-to-red gradient drains from the right. Its left edge
    # stays anchored even when the white stagger gauge below is empty.
    bar = cv2.inRange(frame[35:49, 455:479], (20, 135, 230), (100, 210, 255))
    rows = np.count_nonzero(bar, axis=1) >= 20
    if 4 <= np.count_nonzero(rows) <= 8 and rows[6] and rows[7]:
        return True
    # HP can round down to zero pixels before the boss dies. Both edges
    # must span the depleted track. The status icon alone cannot start a fight.
    sliver = np.all(np.count_nonzero(bar[5:8, :4], axis=1) >= 2)
    if sliver or (in_combat and boss_status_visible(frame)):
        top, track, bottom = frame[[37, 41, 44], 480:830].min(axis=2).astype(np.int16)
        contrast = np.minimum(top, bottom) - track
        if np.mean(contrast > 30) > 0.8:
            return True
    # When staggered the fill flashes white. Its two bright edges span
    # the entire gauge, even across the dark part to the right of the fill.
    edges = frame[[37, 45], 455:830].min(axis=2)
    outlined = np.all(np.mean(edges > 150, axis=1) > 0.8)
    fill = frame[40:44, 455:471, 2]
    return outlined and np.mean(fill > 235) > 0.8


def enemy_visible(frame, *, in_combat=False):
    if boss_visible(frame, in_combat=in_combat):
        return True
    # Hit effects can join the edge of a health bar. Keep horizontal runs
    # before measuring its shape. At close range ordinary bars can overlap
    # the minimap or the boss area, especially just after a switch.
    scene = frame[:477]
    blue, green, red = cv2.split(scene)
    # Staggered enemies have a glowing, striped variant of the red bar.
    mask = cv2.inRange(scene, (35, 35, 165), (175, 175, 255))
    mask[cv2.subtract(red, cv2.max(blue, green)) < 75] = 0
    # Orange scenery near beacons has a much stronger green channel.
    mask[cv2.absdiff(blue, green) > 22] = 0
    stripes = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((1, 7), np.uint8))
    runs = cv2.morphologyEx(stripes, cv2.MORPH_OPEN, np.ones((3, 25), np.uint8))
    for contour in cv2.findContours(runs, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        if not (32 <= w <= 320 and 3 <= h <= 11 and w >= 8 * h):
            continue
        # Red foliage can form horizontal runs. Require an actual level
        # label and a consistent fill colour, even at the top edge.
        label = scene[max(0, y - 4 * h - 4):y, x:x + w]
        if np.count_nonzero(label.min(axis=2) > 180) < 10:
            continue
        bar = scene[y:y + h, x:x + w]
        solid = cv2.inRange(bar, (40, 40, 175), (85, 85, 225))
        if cv2.countNonZero(solid) >= w * h * 0.55:
            return True
        # The striped variant has a bright border on both long edges.
        edges = frame[[y - 1, y + h], x:x + w]
        if np.all(np.mean(edges.min(axis=2) > 150, axis=1) > 0.5):
            return True
    return False


def icon_lit(frame, button):
    x, y = button
    icon = frame[y - 24:y + 25, x - 24:x + 25]
    return np.count_nonzero(icon.min(axis=2) > 215) >= 160


def touch_pulse(frame, button):
    # Enhanced attacks and skills can cover the gold contact ring. The
    # outer ripple remains visible as a thin, high-contrast circle on touch.
    x, y = button
    angle = np.arange(64) * (2 * np.pi / 64)
    radius = 77 if button == ATTACK else 58
    radii = np.arange(radius - 10, radius + 10)[:, None]
    ring = frame[np.rint(y - 1 + radii * np.sin(angle)).astype(int),
                 np.rint(x - 1 + radii * np.cos(angle)).astype(int)]
    light = ring.min(axis=2).astype(int)
    peak = light[4:-4]
    bright = (peak > 185) & (peak - light[:-8] > 45) & (peak - light[8:] > 45)
    return bright.any(axis=0).mean() > 0.5


def liberation_ready(frame):
    # A partial energy arc can be nearly full while the central glyph is
    # still grey. A ready button has both a white glyph and a luminous ring.
    x, y = LIBERATION
    if not icon_lit(frame, LIBERATION) or skill_cooldown(frame, LIBERATION):
        return False
    # Screen-wide flashes light up both the ring and the glyph background.
    if np.count_nonzero(frame[y - 20:y + 21, x - 20:x + 21].min(axis=2) < 155) < 200:
        return False
    angle = np.arange(64) * (2 * np.pi / 64)
    radii = np.arange(33, 39)[:, None]
    ring = frame[np.rint(y + radii * np.sin(angle)).astype(int),
                 np.rint(x + radii * np.cos(angle)).astype(int)]
    return (ring.max(axis=2) > 225).any(axis=0).mean() > 0.8


def lucilla_transformed(frame):
    # In this form the pistol is replaced by a diagonal blade and
    # switching is locked. The skill area alone can also be dark on hit.
    x, y = ATTACK
    white = frame[y - 24:y + 25, x - 24:x + 25].min(axis=2) > 210
    blade = white[:16, -17:].sum() > 80 and white[-17:, :16].sum() > 45
    return blade and white[:16, :16].sum() < 40 and white[-17:, -17:].sum() < 40


def hiyuki_heavy_ready(frame):
    # The cyan arrow above the attack button prompts a charged strike.
    arrow = cv2.inRange(frame[498:511, 1011:1037], (213, 194, 85), (255, 255, 210))
    return cv2.countNonZero(arrow) > arrow.size * 0.55


def hiyuki_second_stage(frame):
    # The first cast replaces the blue button with a violet finisher
    # instead of going on cooldown. Only the finisher requires a hold.
    x, y = LIBERATION
    angle = np.arange(64) * (2 * np.pi / 64)
    ring = frame[np.rint(y + 35 * np.sin(angle)).astype(int), np.rint(x + 35 * np.cos(angle)).astype(int)]
    blue, green, red = ring.astype(int).T
    return ((blue - green > 45) & (red - green > 15)).mean() > 0.45


def switch_locked(frame, active):
    # A violet finisher normally has a white glyph. During hit stun the
    # glyph dims while the portraits and even the attack button stay lit.
    return active == 'hiyuki' and hiyuki_second_stage(frame) and not icon_lit(frame, LIBERATION)


def visible_hp(frame):
    # Average across the bar because the HP digits obscure part of its fill.
    health = frame[677:684, 537:735]
    return np.count_nonzero(health.min(axis=2) > 185) / len(health)


class AndroidAutoCombatTask(AndroidCombatBase):
    # Landing and switching can briefly obscure the jump icon or portraits.
    layout_attempts = 5

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Fixed team auto combat'
        self.description = ('Hiyuki, Lucilla and Suisui. Use IPC and touch controls. '
                            'Wait for an enemy health bar and fight one encounter.')
        self.default_config = {'Practice one rotation': False, 'Use Liberation': True}
        self.config_description = {
            'Practice one rotation': 'Use skills and switch back once without requiring an enemy.',
        }

    def team(self, frame):
        # The active character is hidden. Identify both reserves independently
        # since the outgoing character can occupy either portrait slot.
        slots = {}
        for slot, y in enumerate(TEAM_Y):
            # Returning from the map can shift both portraits 20 px left.
            box = Box(1125, y - 28, 80, 56)
            # Intro-ready portraits have a bright animated outline.
            matches = [name for name in NEXT_MEMBER
                       if self.find_one('team_' + name, frame=frame, box=box, threshold=0.76)]
            if len(matches) != 1 or matches[0] in slots:
                return None
            # A defeated reserve still matches its portrait. Never tap it
            # without a visible HP segment, since that opens a revive dialog.
            health = frame[y + 28:y + 32, 1121:1204]
            low_hp = cv2.inRange(health, (15, 0, 95), (85, 60, 225))
            if np.count_nonzero(health.min(axis=2) > 175) < 5 and cv2.countNonZero(low_hp) < 5:
                return None
            slots[matches[0]] = slot
        active, = NEXT_MEMBER.keys() - slots.keys()
        return active, slots

    def ready(self, frame):
        if frame is None or frame.shape != (720, 1280, 3):
            return False
        # Bright hit effects can obscure the menu or sprint button. Require
        # the touch jump control and an independent, undimmed HUD anchor.
        jump = self.find_one('world_jump', frame=frame, threshold=0.75)
        if not jump or self.team(frame) is None:
            return False
        for name in ('world_terminal', 'world_run'):
            box = self.find_one(name, frame=frame)
            if box and np.mean(box.crop_frame(frame).min(axis=2) > 210) > 0.05:
                return True
        return False

    def action_frame(self, active, deadline, practice, entering=False, *, switching=False):
        # A transient occlusion must neither trigger more taps nor end a fight
        # immediately. Require two observations before engaging or resuming.
        seen = not entering
        until = min(deadline, monotonic() + (12 if entering else 4))
        while monotonic() < until:
            frame = self.combat_frame()
            current, slots = self.team(frame)
            if current != active:
                raise RuntimeError('Unexpected active character')
            if monotonic() >= until:
                return None
            if practice:
                return frame, slots
            visible = enemy_visible(frame, in_combat=not entering)
            can_act = visible and not (switching and switch_locked(frame, active))
            if can_act and seen:
                return frame, slots
            seen = can_act
            self.sleep(0.12)

    def change_character(self, touch, slot, active, expected, deadline, practice):
        for attempt in range(2):
            with touch.finger(1, 1173, TEAM_Y[slot]):
                touch.hold(0.08)
            self.sleep(1.1)
            # A hit can cancel switching. Only retry once after observing
            # the same living team, target slot and enemy on consecutive
            # frames. A missing portrait or delayed switch must not be tapped.
            unchanged = 0
            waiting_for_recovery = False
            for sample in range(18):
                need_more_frames = waiting_for_recovery and unchanged < 3 and monotonic() < deadline
                if sample >= 6 and not need_more_frames:
                    break
                self.sleep(0.1)
                self.verify_target()
                frame = self.next_frame()
                if not self.ready(frame):
                    unchanged = 0
                    continue
                current, slots = self.team(frame)
                if current == expected:
                    self.info_add('Confirmed switches')
                    return
                if current != active or slots[expected] != slot:
                    raise RuntimeError('Unexpected team while switching')
                if not practice and attempt == 0 and switch_locked(frame, active):
                    waiting_for_recovery = True
                    unchanged = 0
                    continue
                unchanged = unchanged + 1 if enemy_visible(frame, in_combat=True) else 0
            if practice or unchanged < 3 or monotonic() >= deadline:
                break
        raise RuntimeError('Character switch unconfirmed')

    def cast_liberation(self, touch, active, deadline, *, finisher=False):
        with touch.finger(1, *LIBERATION):
            touch.hold(0.75 if finisher else 0.12)
        # The cutscene hides the whole HUD. Do not interpret it as a lost
        # enemy or send more input before the same character returns.
        until = min(deadline, monotonic() + (22 if active == 'lucilla' else 8))
        self.sleep(0.6)
        recovered = False
        while monotonic() < until:
            self.verify_target()
            frame = self.next_frame()
            if self.ready(frame):
                if self.team(frame)[0] != active:
                    raise RuntimeError('Unexpected active character after liberation')
                advanced = active == 'hiyuki' and not finisher and hiyuki_second_stage(frame)
                spent = advanced or not liberation_ready(frame)
                if spent and recovered:
                    self.info_add('Confirmed combat inputs')
                    self.info_add('Confirmed liberations')
                    return
                recovered = spent
            else:
                recovered = False
            self.sleep(0.12)
        if monotonic() < deadline:
            raise RuntimeError('Liberation unconfirmed, stopping without retry')

    def wait_for_skill_feedback(self, active, before, frame, deadline):
        # A cooldown can arrive after the contact ripple has already faded.
        # Keep observing the same cast without extending or repeating the tap.
        start_hp = visible_hp(before)
        start = monotonic()
        until = min(deadline, start + 0.6)
        disabled = False
        recovered = False
        while monotonic() < until:
            if not self.ready(frame) or self.team(frame)[0] != active:
                break
            if skill_cooldown(frame):
                return 'confirmed'
            if not enemy_visible(frame, in_combat=True):
                break
            # Hiyuki can lose control before her HP bar updates. Require
            # both damage and two recovered frames to skip a lost cast.
            if active == 'hiyuki' and not icon_lit(frame, SKILL):
                disabled = True
                recovered = False
                until = min(deadline, start + 2.5)
            elif disabled:
                damaged = 12 <= visible_hp(frame) <= start_hp - 10
                if damaged and recovered:
                    return 'interrupted'
                recovered = damaged
            self.sleep(0.08)
            self.verify_target()
            frame = self.next_frame()
        return 'unconfirmed'

    def use_button(self, touch, button, active, *, heavy=False, before=None, deadline=None):
        radius = 51 if button == ATTACK else 38

        def confirmed(frame):
            if pressed(frame, button, radius) or touch_pulse(frame, button):
                return True
            return button != ATTACK and skill_cooldown(frame, button)

        charging = active == 'lucilla' and button == SKILL
        with touch.finger(1, *button):
            if charging or heavy:
                # A hit can obscure the portraits during Lucilla's charge.
                # Confirm the original contact, never repeat it on recovery.
                for delay in (0.08, 0.04, 0.04, 0.06, 0.1, 0.1):
                    touch.hold(delay)
                    frame = touch.capture.get_frame()
                    if frame is not None and frame.shape == (720, 1280, 3) and confirmed(frame):
                        touch.hold(1.25 if charging else 0.48)
                        break
                else:
                    raise RuntimeError(f'{active} charge unconfirmed')
            else:
                # Feedback can arrive after release. Extending the press to
                # wait for a cloud frame can turn a basic attack into a heavy.
                # The outer ripple can fade before release at 60 fps.
                # Sample it during the same short tap, never replay a tap.
                touch.hold(0.06)
                early = touch.capture.get_frame()
                touch.hold(0.05)
                frame = touch.capture.get_frame()
        if not charging and not heavy:
            # Only look for the ring/cooldown here. The HUD can animate away
            # during an attack. action_frame revalidates it before any input.
            for attempt in range(10):
                if attempt >= 2:
                    self.sleep(0.025)
                    frame = self.next_frame()
                sample = early if attempt == 0 else frame
                if sample is not None and sample.shape == (720, 1280, 3) and confirmed(sample):
                    break
            else:
                feedback = 'unconfirmed'
                if button == SKILL and before is not None and deadline is not None:
                    feedback = self.wait_for_skill_feedback(active, before, frame, deadline)
                if feedback == 'interrupted':
                    self.log_info('Hiyuki skill interrupted by damage, skipping without retry')
                    return
                if feedback != 'confirmed':
                    raise RuntimeError(f'{active} touch unconfirmed at {button}')
        self.info_add('Confirmed combat inputs')
        if button != ATTACK:
            self.sleep(0.65)

    def finish_transformation(self, touch, state, deadline, practice):
        # Recheck the enemy and the transformation between short holds.
        # Never switch blindly when the form or combat timer expires.
        until = min(deadline, monotonic() + 16)
        while state and lucilla_transformed(state[0]):
            if monotonic() >= until:
                return None
            self.use_button(touch, ATTACK, 'lucilla', heavy=True)
            state = self.action_frame('lucilla', until, practice)
        return state

    def run(self):
        self.report = None
        self.info_clear()
        for key in ('Confirmed switches', 'Confirmed combat inputs', 'Confirmed liberations', 'Completed rotations'):
            self.info_set(key, 0)
        touch = MuMuTouch(self.executor)
        practice = self.config.get('Practice one rotation') is True
        use_liberation = not practice and self.config.get('Use Liberation', True) is True
        active, _ = self.team(self.combat_frame())
        start = active
        deadline = monotonic() + 90
        state = self.action_frame(active, deadline, practice, entering=True, switching=True)
        if active == 'lucilla':
            state = self.finish_transformation(touch, state, deadline, practice)
        while state:
            # Observe the previously hidden third portrait before attacking.
            _, slots = state
            target = NEXT_MEMBER[active]
            self.change_character(touch, slots[target], active, target, deadline, practice)
            active = target
            buttons = (SKILL, ECHO)
            if use_liberation:
                buttons += (LIBERATION,)
            buttons += (ATTACK,) * NORMAL_ATTACKS[active]
            # Hiyuki can finish charging during her enhanced attack chain.
            if use_liberation and active == 'hiyuki':
                buttons += (LIBERATION,)
            for index, button in enumerate(buttons):
                state = self.action_frame(active, deadline, practice)
                if not state:
                    break
                frame, _ = state
                if active == 'lucilla' and lucilla_transformed(frame):
                    state = self.finish_transformation(touch, state, deadline, practice)
                    break
                if button == LIBERATION:
                    if liberation_ready(frame):
                        finisher = active == 'hiyuki' and hiyuki_second_stage(frame)
                        if not finisher or index == len(buttons) - 1:
                            self.cast_liberation(touch, active, deadline, finisher=finisher)
                    continue
                # Knockback can disable a skill without showing a timer.
                if button != ATTACK and (not icon_lit(frame, button) or skill_cooldown(frame, button)):
                    continue
                heavy = not practice and active == 'hiyuki' and button == ATTACK and hiyuki_heavy_ready(frame)
                self.use_button(touch, button, active, heavy=heavy, before=None if practice else frame, deadline=deadline)
            if not state:
                break
            if active == start:
                current, _ = self.team(self.combat_frame())
                if current != start:
                    raise RuntimeError('Original character not confirmed')
                self.info_add('Completed rotations')
                if practice:
                    break
            state = self.action_frame(active, deadline, practice, switching=True)
        self.report = dict(self.info)
        return self.report
