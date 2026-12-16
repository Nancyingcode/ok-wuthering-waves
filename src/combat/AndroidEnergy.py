"""Energy and intro indicators on the 1280×720 cloud touch HUD."""

from enum import Enum, auto

import numpy as np

from src.combat.AndroidRotation import LIBERATION

DODGE = (1133, 630)


class Energy(Enum):
    UNKNOWN = auto()
    NOT_READY = auto()
    READY = auto()


def _circle(x, y, inner, outer):
    angle = np.arange(96) * (2 * np.pi / 96)
    radius = np.arange(inner, outer + 1)[:, None]
    return (np.rint(y + radius * np.sin(angle)).astype(int),
            np.rint(x + radius * np.cos(angle)).astype(int))


_CONCERTO = _circle(498, 658.5, 15, 17)
_RESONANCE = _circle(*LIBERATION, 27, 44)
# The reserve column moves left after teleporting. Keep both positions
# independent so two partial arcs cannot combine into a positive match.
_PORTRAITS = tuple(tuple(_circle(x, y, 26, 49) for x in (1154, 1173)) for y in (183, 275))


def concerto(frame):
    # The elemental glyph identifies the gauge even when the arc is empty.
    # The two supported teams use Glacio (blue) and Spectro (gold).
    blue, green, red = frame[648:669, 488:509].astype(int).transpose(2, 0, 1)
    ice = (blue - red > 48) & (blue > 145)
    light = (green - blue > 40) & (red > 160)
    if 0.22 < ice.mean() < 0.85 and light.mean() < 0.2:
        channel, background = 0, 2
    elif 0.22 < light.mean() < 0.85 and ice.mean() < 0.2:
        channel, background = 1, 0
    else:
        return Energy.UNKNOWN
    # Red hit effects bleed into the outer pixel of this three-pixel arc.
    # Require both broad coverage and a continuous line at some radius.
    arc = frame[_CONCERTO].astype(int)
    colour = arc[:, :, channel]
    contrast = colour - arc[:, :, background]
    filled = (contrast.mean(axis=0) > 24) & (colour.mean(axis=0) > 145)
    line = ((contrast > 24) & (colour > 145)).any(axis=0)
    gap = ~line & ~np.roll(line, 1) & ~np.roll(line, 2)
    if filled.mean() >= 0.89 and line.mean() >= 0.95 and not gap.any():
        return Energy.READY
    if filled.mean() < 0.89:
        return Energy.NOT_READY
    return Energy.UNKNOWN


def resonance(frame):
    # A white flash can light the entire rim. Require a visible central
    # glyph and a coloured arc. Cooldown and castability are separate checks.
    x, y = LIBERATION
    center = frame[y - 19:y + 20, x - 19:x + 20].min(axis=2)
    if center.std() < 12 or np.count_nonzero(center < 155) < 200:
        return Energy.UNKNOWN
    arc = frame[_RESONANCE]
    bright = arc.max(axis=2).astype(int)
    white = arc.min(axis=2).astype(int)
    # The narrow blue rim can turn almost white on bright terrain. Check
    # contrast on both sides to distinguish it from a bright background.
    peak = np.maximum(bright[4:-4] - np.maximum(bright[:-8], bright[8:]),
                      white[4:-4] - np.maximum(white[:-8], white[8:]))
    lit = bright[4:-4] > 207
    coloured = (bright - white)[4:-4] > 28
    coverage = (lit & coloured).any(axis=0).mean()
    distinct = (lit & (peak > 23)).any(axis=0).mean()
    if coverage > 0.72 and distinct > 0.92:
        return Energy.READY
    if coverage < 0.8 and distinct < 0.8 and center.mean() < 155:
        return Energy.NOT_READY
    return Energy.UNKNOWN


def intro_prompt(frame, slot):
    # A hidden portrait is not evidence that an earlier prompt cleared.
    y = 186 + slot * 92
    bar = frame[y + 28:y + 32, 1121:1204].min(axis=2)
    portrait = frame[y - 22:y + 22, 1138:1192]
    if np.count_nonzero(bar > 175) < 5 or portrait.std() < 20:
        return Energy.UNKNOWN
    uncertain = False
    for circle in _PORTRAITS[slot]:
        # Animated white lines expand around the portrait. Look for a
        # thin local highlight above the HP bar, excluding the face itself.
        rim = frame[circle].min(axis=2).astype(int)[:, np.r_[0:6, 42:96]]
        peaks = (rim[2:-2] > 150) & (rim[2:-2] - np.maximum(rim[:-4], rim[4:]) > 40)
        coverage = peaks.any(axis=0).mean()
        if coverage > 0.55 and peaks.sum(axis=1).max() >= 12:
            return Energy.READY
        if coverage > 0.4:
            uncertain = True
    return Energy.UNKNOWN if uncertain else Energy.NOT_READY
