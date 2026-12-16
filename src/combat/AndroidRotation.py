"""Touch HUD recognition and per-character decisions. Input belongs to the combat task."""

from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np

SKILL = (912, 637)
ATTACK = (1025, 566)
ECHO = (912, 513)
LIBERATION = (829, 574)

DEFAULT_TEAM = ('hiyuki', 'lucilla', 'suisui')
DEFAULT_ORDER = (1, 3, 2)
DEFAULT_ROTATION = tuple(DEFAULT_TEAM[position - 1] for position in DEFAULT_ORDER)


def next_member(rotation, active):
    return rotation[(rotation.index(active) + 1) % len(rotation)]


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


def icon_lit(frame, button):
    x, y = button
    icon = frame[y - 24:y + 25, x - 24:x + 25]
    return np.count_nonzero(icon.min(axis=2) > 215) >= 160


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
    # The finisher is available before its ring turns violet. The split
    # white disc distinguishes this blue phase from the first cast.
    x, y = LIBERATION
    angle = np.arange(64) * (2 * np.pi / 64)
    ring = frame[np.rint(y + 35 * np.sin(angle)).astype(int), np.rint(x + 35 * np.cos(angle)).astype(int)]
    blue, green, red = ring.astype(int).T
    if ((blue - green > 45) & (red - green > 15)).mean() > 0.45:
        return True
    white = frame[y - 20:y + 21, x - 20:x + 21].min(axis=2) > 210
    return (white[3:16, 16:27].mean() > 0.75 and white[22:33, 26:36].mean() > 0.8
            and white[24:32, 8:13].mean() < 0.2 and white[19:23, 18:24].mean() < 0.15)


@dataclass(frozen=True)
class CombatAction:
    button: tuple[int, int]
    heavy: bool = False
    finisher: bool = False
    in_combo: bool = False


@dataclass(frozen=True)
class CharacterStrategy:
    normal_attacks: int
    skill_charge: float = 0
    liberation_timeout: int = 8
    heavy_prompt: Callable | None = None
    finisher_prompt: Callable | None = None
    transformation: Callable | None = None

    def transformed(self, frame):
        return self.transformation is not None and self.transformation(frame)

    def second_stage(self, frame):
        return self.finisher_prompt is not None and self.finisher_prompt(frame)

    def switch_locked(self, frame):
        # A violet finisher normally has a white glyph. During hit stun the
        # glyph dims while the portraits and even the attack button stay lit.
        return self.second_stage(frame) and not icon_lit(frame, LIBERATION)

    def buttons(self, use_liberation):
        buttons = (SKILL, ECHO)
        if use_liberation:
            buttons += (LIBERATION,)
        buttons += (ATTACK,) * self.normal_attacks
        # Hiyuki can finish charging during her enhanced attack chain.
        if use_liberation and self.finisher_prompt is not None:
            buttons += (LIBERATION,)
        return buttons

    def action(self, frame, buttons, index, practice, *, resonance_ready=True):
        button = buttons[index]
        if button == LIBERATION:
            if practice or not resonance_ready or not liberation_ready(frame):
                return None
            finisher = self.second_stage(frame)
            if finisher and index != len(buttons) - 1:
                return None
            return CombatAction(button, finisher=finisher)
        if button == ATTACK:
            heavy = not practice and self.heavy_prompt is not None and self.heavy_prompt(frame)
            in_combo = not practice and index > 0 and buttons[index - 1] == ATTACK
            return CombatAction(button, heavy=heavy, in_combo=in_combo)
        # Knockback can disable a skill without showing a timer.
        if not practice and button == SKILL and self.switch_locked(frame):
            return None
        if icon_lit(frame, button) and not skill_cooldown(frame, button):
            return CombatAction(button)


STRATEGIES = {
    'hiyuki': CharacterStrategy(normal_attacks=6, heavy_prompt=hiyuki_heavy_ready, finisher_prompt=hiyuki_second_stage),
    'lucilla': CharacterStrategy(normal_attacks=2, skill_charge=1.25, liberation_timeout=22,
                                 transformation=lucilla_transformed),
    'suisui': CharacterStrategy(normal_attacks=2),
    'verina': CharacterStrategy(normal_attacks=3),
}


def switch_locked(frame, active):
    return STRATEGIES[active].switch_locked(frame)
