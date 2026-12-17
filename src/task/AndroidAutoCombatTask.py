"""One encounter or one practice rotation on the cloud touch HUD."""

import json
from collections import deque
from contextlib import contextmanager, suppress
from time import monotonic, monotonic_ns

import cv2
import numpy as np
from ok import Box

from src.combat.AndroidEnergy import DODGE, Energy, concerto, intro_prompt, resonance
from src.combat.AndroidRotation import (ATTACK, ECHO, LIBERATION, SKILL, STRATEGIES,
                                        hiyuki_heavy_ready, hiyuki_second_stage, icon_lit, liberation_ready,
                                        lucilla_transformed, next_member, skill_cooldown, switch_locked)
from src.combat.AndroidTeam import DEFAULT_LINEUP, AndroidTeam, add_team_settings, configured_team, farm_team
from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidCombatTask import AndroidCombatBase, TEAM_Y, pressed


class CombatStop(RuntimeError):
    def __init__(self, outcome, reason):
        super().__init__(reason)
        self.outcome = outcome


class CombatLayoutUnconfirmed(RuntimeError):
    """The combat HUD did not recover within the target-loss window."""


class CombatInputUnconfirmed(RuntimeError):
    """Do not replay the input. A farm task can retreat to a beacon instead."""


class _SwitchTrace:
    """One switch only. The two bounded observation windows retain scalars, never frames."""

    def __init__(self):
        self.start = monotonic_ns()
        self.events = []

    def mark(self, event, **fields):
        entry = dict(ms=(monotonic_ns() - self.start) // 1_000_000, event=event, **fields)
        self.events.append(entry)
        return entry


class _VictoryTrace:
    """Keep the last target-loss window and its lead-in without retaining screenshots."""

    def __init__(self):
        self.start = monotonic_ns()
        self.events = deque(maxlen=96)
        self.window = 0
        self.last_change = None
        self.last_cast = None
        self.previous = self.overlap = None

    def mark(self, event, frame=None, *, baseline=None, raw=None, **fields):
        # A missing baseline disables the fallback. An observed mask with zero
        # pixels is valid, so never collapse these two states in diagnostics.
        with suppress(Exception):
            entry = dict(ms=(monotonic_ns() - self.start) // 1_000_000, event=event, **fields)
            if event == 'window':
                self.window += 1
            entry['window'] = self.window
            entry['baseline'] = None if baseline is None else int(np.count_nonzero(baseline))
            if event != 'lost':
                self.previous = self.overlap = None
            if frame is not None:
                entry['objective'] = int(objective_pixels(frame))
                entry['hp_red_fraction'] = round(float(boss_fill_fraction(frame)), 4)
                if event == 'lost':
                    # Raw overlap is diagnostic only. It may span an uncleared
                    # objective and must never seed the production evidence.
                    mask = raw if raw is not None else echo_highlights(frame)
                    entry['raw3'] = None
                    if self.overlap is not None:
                        entry['raw3'] = int(np.count_nonzero(mask & self.overlap))
                    self.overlap = None if self.previous is None else mask & self.previous
                    self.previous = mask
                else:
                    entry['boss'] = bool(boss_visible(frame, in_combat=True))
            if event == 'target' and (baseline is not None or fields['had_baseline']):
                if baseline is None:
                    entry['change'] = 'clear'
                else:
                    entry['change'] = 'replace' if fields['had_baseline'] else 'set'
                self.last_change = entry
            if event == 'liberation_before':
                self.last_cast = entry
            self.events.append(entry)

    def report(self, logger, previous_drops):
        # Diagnostics must not replace the original stop or delay it with more captures.
        with suppress(Exception):
            data = dict(previous_drops=sorted(previous_drops), last_change=self.last_change,
                        last_cast=self.last_cast, events=list(self.events))
            logger.warning('Wanji victory evidence ' + json.dumps(data, separators=(',', ':')))


def bright_echo_timer(frame):
    # A flash lifts the entire translucent timer above the normal outline
    # threshold. Require an isolated decimal between two visible digits.
    x, y = ECHO
    decimal = frame[y + 3:y + 12, x + 5:x + 11].min(axis=2)
    dot = decimal[3:6, 1:-1].mean()
    if dot < 225 or dot - decimal[3:6, [0, -1]].mean() < 70:
        return False
    if dot - max(decimal[:2, 1:-1].mean(), decimal[-2:, 1:-1].mean()) < 35:
        return False
    digits = frame[y - 8:y + 7, x - 10:x + 26].min(axis=2)
    return np.count_nonzero(digits[:, :15] > 218) > 40 and np.count_nonzero(digits[:, -15:] > 218) > 40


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
    runs = cv2.morphologyEx(stripes, cv2.MORPH_OPEN, np.ones((3, 6 if in_combat else 25), np.uint8))
    for contour in cv2.findContours(runs, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        # Hit effects can touch the crop boundary and look like a short
        # fill. Both edges of the empty track must be inside the scene.
        track_visible = y >= 18 and y + h + 1 < scene.shape[0] and x + 66 <= scene.shape[1]
        if in_combat and 6 <= w < 24 and 3 <= h <= 5 and track_visible:
            # Small enemies have no white stagger gauge. The centred level
            # label and both edges of their dark HP track survive knockback.
            label = scene[y - 18:y - 5, x + 18:x + 54].min(axis=2) > 180
            if 30 <= label.sum() <= 150 and np.count_nonzero(label.any(axis=1)) >= 6:
                top, track, bottom = scene[[y - 2, y + 1, y + h + 1], x + 12:x + 66].min(axis=2)
                if np.mean(np.minimum(top, bottom) > track.astype(int) + 25) > 0.8:
                    return True
        if in_combat and 8 <= w < 80 and 3 <= h <= 8 and y >= 28:
            # At close range even 60 px of HP can stop short of the label.
            # Require the long stagger gauge below it to exclude red scenery.
            label = scene[y - 28:y, x + 48:x + 150]
            gauge = scene[y + h + 2:y + h + 9, x:x + 105]
            if gauge.size and np.count_nonzero(label.min(axis=2) > 180) >= 15:
                bright = np.count_nonzero(gauge.min(axis=2) > 145, axis=1)
                if 1 <= np.count_nonzero(bright > 80) <= 3:
                    return True
        # Close-up stagger stripes can include the border in the red mask.
        # Allow a one-pixel shift only with the level and a separate thin
        # white gauge below both bright edges.
        if in_combat and 100 <= w <= 320 and 8 <= h <= 13 and y >= 28:
            label = scene[y - 28:y - 3, x:x + w].min(axis=2)
            if np.count_nonzero(label > 180) >= 30:
                strip = scene[y - 1:y + h + 10, x:x + w].min(axis=2)
                lines = np.mean(strip > 150, axis=1) > 0.7
                gauge_rows = np.count_nonzero(lines[h + 4:])
                if lines[:2].any() and lines[h:h + 2].any() and 1 <= gauge_rows <= 4:
                    return True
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
    return in_combat and distant_enemy_visible(scene, stripes)


def distant_enemy_visible(scene, stripes):
    # Knockback can shrink the fill to two rows. Keep the normal mask
    # strict and require the level, empty track and remaining stagger gauge.
    runs = cv2.morphologyEx(stripes, cv2.MORPH_OPEN, np.ones((2, 16), np.uint8))
    for contour in cv2.findContours(runs, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        track_visible = y >= 17 and y + h + 1 < scene.shape[0] and x + 100 <= scene.shape[1]
        if not (16 <= w <= 40 and 2 <= h <= 4 and track_visible):
            continue
        level = scene[y - 17:y - 3, x + 34:x + 82].min(axis=2) > 180
        if not (15 <= level.sum() <= 120 and np.count_nonzero(level.any(axis=1)) >= 5):
            continue
        top, track, bottom = scene[[y - 3, y, y + h + 1], x + 40:x + 100].min(axis=2)
        if np.mean(np.minimum(top, bottom) > track.astype(int) + 25) < 0.75:
            continue
        gauge = scene[y + h + 2:y + h + 6, x:x + 45].min(axis=2)
        if 1 <= np.count_nonzero(np.sum(gauge > 145, axis=1) >= 32) <= 2:
            return True
    return False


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


def visible_hp(frame):
    # Average across the bar because the HP digits obscure part of its fill.
    health = frame[677:684, 537:735]
    return np.count_nonzero(health.min(axis=2) > 185) / len(health)


def fresh_damage_trail(before, frame):
    # HP digits can hide a small loss. To the right of the digits a hit
    # replaces white fill with a red strip touching the remaining white bar.
    old = before[678:683, 680:732].min(axis=2) > 185
    bar = frame[678:683, 680:732]
    white = np.count_nonzero(bar.min(axis=2) > 185, axis=0) >= 4
    red = cv2.inRange(bar, (15, 0, 145), (95, 85, 225))
    lost = np.count_nonzero(old & (red > 0), axis=0) >= 4
    # The boundary can include one blended column between white and red.
    edge = white[:-3].copy()
    edge[1:] |= white[:-4]
    return np.any(edge & lost[1:-2] & lost[2:-1] & lost[3:])


def zero_hp(frame):
    # The red fill can keep draining after a fatal hit. With this team's
    # five-digit max HP, "0/" is centred at a fixed offset. Check the hollow
    # zero, the slash and the blank space before it to exclude e.g. "10/".
    digits = frame[676:685, 610:621].min(axis=2)
    ink = digits > 150
    return (np.count_nonzero(frame[676:685, 590:609].min(axis=2) > 150) < 4
            and ink[2:7, 0].sum() >= 4 and ink[2:7, 4:6].sum() >= 7
            and digits[2:7, 2:4].mean() < 105 and ink[[0, 8], 1:5].sum() >= 4
            and ink[:4, 9:11].sum() >= 3 and ink[4:, 7:9].sum() >= 3)


def echo_highlights(frame):
    # Golden facets on a stationary Echo persist across frames, unlike
    # attack flashes. Exclude the quest tracker, controls and screen edges.
    blue, green, red = cv2.split(frame[153:470, 350:915].astype(np.int16))
    return ((red > 230) & (blue >= 130) & (green - blue >= 16) & (green - blue < 56)
            & (red - green > 10) & (red - green < 50))


def objective_pixels(frame):
    return np.count_nonzero(frame[309:327, 68:221].min(axis=2) > 185)


def objective_badge_pixels(frame):
    # The purple tracker badge stays beside the objective even when a
    # bright floor or a full-screen flash washes out the text.
    blue, green, red = cv2.split(frame[305:330, 30:65].astype(np.int16))
    return np.count_nonzero((blue > 155) & (blue - green > 38) & (blue - red > 28))


def objective_cleared(frame):
    bright_text = np.count_nonzero(frame[309:327, 68:221].min(axis=2) > 210)
    return bright_text < 80 and objective_badge_pixels(frame) < 40


def boss_fill_fraction(frame):
    return np.mean(frame[40:43, 455:834, 2] > 212)


def final_boss_phase(frame):
    # Only use the Echo fallback after observing both the active objective
    # and the last part of the health bar. A reset also hides the objective.
    return objective_pixels(frame) > 450 and boss_fill_fraction(frame) < 0.2


class AndroidAutoCombatTask(AndroidCombatBase):
    single_encounter = True
    trace_switch_failures = False
    trace_victory_failures = False
    # Landing and switching can briefly obscure the jump icon or portraits.
    layout_attempts = 9
    target_loss_seconds = 5
    combat_seconds = 90

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Single encounter auto combat'
        self.description = ('Match slots 1–3 to your in-game team. Use IPC and touch controls. '
                            'Combat starts when an enemy health bar appears.')
        self.default_config = {'Practice one rotation': False, 'Use Liberation': True, 'Recover at beacon': False}
        self.config_description = {
            'Practice one rotation': 'Use skills and switch back once without requiring an enemy.',
            'Recover at beacon': 'On low HP or defeat, travel once to a visible Resonance Nexus and stop.',
        }
        if self.single_encounter:
            add_team_settings(self)
        if type(self) is AndroidAutoCombatTask:
            self.default_config['Use cloud Android team code'] = False
            self.config_description['Use cloud Android team code'] = (
                'Run trusted local Python from Character Code for this team. Practice skips Liberation.')
        self._run_team = None
        self.reset_encounter()

    @property
    def lineup(self):
        return self._run_team or DEFAULT_LINEUP

    @contextmanager
    def use_team(self, team=None):
        """Bind the card's team or a caller's AndroidTeam for the whole run.

        Enter before navigation, call fight() for each attempt, and keep
        settlement and recovery inside the scope. Use lineup.slots on the
        party screen. Only the combat loop follows lineup.rotation.
        """
        # Navigation, combat and retreat must agree on the same portraits.
        # A daily run must never persist its selection in the standalone card.
        if not self.single_encounter:
            team = farm_team(self.config, team=team)
        elif team is None:
            team = configured_team(self.config)
        elif not isinstance(team, AndroidTeam):
            raise ValueError('Expected a validated Android team.')
        previous = self._run_team
        self._run_team = team
        self.reset_encounter()
        try:
            yield team
        finally:
            self._run_team = previous
            self.reset_encounter()

    def reset_encounter(self):
        # Reports and farm totals belong to the run. Evidence and the input
        # skip budget belong only to one attempt, even after a failed switch.
        self.skipped_inputs = 0
        self._switches_at_start = self.info.get('Confirmed switches', 0)
        self.last_frame = None
        self.engaged_at = None
        self.boss_fight = False
        self.last_boss_highlights = None
        self.initial_boss_highlights = None
        self.liberation_highlights = None
        self.previous_drops = set()
        self._victory_trace = _VictoryTrace() if self.trace_victory_failures else None

    def team(self, frame, *, check_health=True, reject_mismatch=False, rows=None):
        # The active character is hidden. Identify both reserves independently
        # since the outgoing character can occupy either portrait slot.
        slots = {}
        for slot, y in enumerate(TEAM_Y):
            # Returning from the map can shift both portraits 20 px left.
            box = Box(1125, y - 28, 80, 56)
            # Intro-ready portraits have a bright animated outline.
            matches = []
            if rows is not None:
                rows.append({})
            for name in STRATEGIES:
                match = self.find_one('team_' + name, frame=frame, box=box, threshold=0.76)
                if match:
                    matches.append(name)
                    if rows is not None:
                        rows[slot][name] = round(float(match.confidence), 4)
            if len(matches) != 1 or matches[0] in slots:
                # The other row may still reveal a member outside the team.
                continue
            if matches[0] not in self.lineup.slots:
                if reject_mismatch:
                    raise RuntimeError('The visible team does not match the selected characters.')
                return None
            # A defeated reserve still matches its portrait. Never tap it
            # without a visible HP segment, since that opens a revive dialog.
            if check_health and self.reserve_health(frame, y) == 'empty':
                continue
            slots[matches[0]] = slot
        if len(slots) != len(TEAM_Y):
            return None
        active, = set(self.lineup.slots) - slots.keys()
        return active, slots

    @staticmethod
    def reserve_health(frame, y):
        health = frame[y + 28:y + 32, 1121:1204]
        if np.count_nonzero(health.min(axis=2) > 175) >= 5:
            return 'normal'
        low = cv2.inRange(health, (15, 0, 95), (85, 60, 225))
        return 'low' if cv2.countNonZero(low) >= 5 else 'empty'

    def health_warning(self, frame):
        reserves = [self.reserve_health(frame, y) for y in TEAM_Y]
        # At low HP the active bar turns red. Digits in the middle stay
        # white even at zero, so only sample the anchored left edge.
        red = cv2.inRange(frame[678:683, 538:562], (0, 0, 110), (105, 100, 255))
        hp = visible_hp(frame)
        low = cv2.countNonZero(red) >= 15 and hp < 45
        down = hp < 25 and zero_hp(frame)
        if down or low or reserves != ['normal', 'normal']:
            if not self.touch_hud(frame) or not self.team(frame, check_health=False):
                return
            if down:
                return 'Death', 'Unconscious'
            if 'empty' in reserves:
                return 'Death', 'Empty reserve HP on touch layout'
            return 'Low HP', 'Red health bar'

    def observe(self):
        self.verify_target()
        frame = self.next_frame()
        return self.check_frame(frame)

    def check_frame(self, frame):
        if frame is None or frame.shape != (720, 1280, 3):
            self.last_frame = None
            return None
        self.last_frame = frame
        if self.find_one('disconnect', frame=frame) or self.find_one('cloud_error', frame=frame):
            raise CombatStop('Disconnected', 'Connection error dialog')
        if self.find_one('unconscious', frame=frame):
            raise CombatStop('Death', 'Unconscious')
        return frame

    def victory_banner(self, frame):
        # Only read the centre after the HUD disappears. The quest tracker
        # says "击败…" throughout a fight and is not a completion message.
        if frame is None or self.engaged_at is None or enemy_visible(frame, in_combat=True):
            return False
        labels = self.ocr(frame=frame, box=Box(360, 75, 560, 300), threshold=0.85)
        titles = ('挑战成功', '战斗胜利', '挑战完成', '目标已击败', 'ChallengeCompleted', 'Victory')
        return any(''.join(label.name.split()) in titles for label in labels)

    def check_settlement(self, frame):
        # Hologram victories hide the controls during slow motion, several
        # seconds before the result title. Observe only, never dismiss it.
        if self.engaged_at is None:
            return
        until = monotonic() + 6
        seen = False
        while frame is not None and monotonic() < until:
            # The normal HUD flashes back once before the title fades in.
            # Only a returning target rules out this transition.
            if enemy_visible(frame, in_combat=True):
                return
            visible = not self.touch_hud(frame) and self.victory_banner(frame)
            if visible and seen:
                raise CombatStop('Victory', 'Victory banner')
            seen = visible
            self.sleep(0.3)
            frame = self.guarded_frame()

    def guarded_frame(self):
        frame = self.observe()
        warning = self.health_warning(frame) if frame is not None else None
        if not warning:
            self.record_boss_phase(frame)
            return frame
        # Hits briefly cover reserve bars. Discard the suspect frame even
        # if the next sample clears it, including during a switch retry.
        self.sleep(0.12)
        check = self.observe()
        if check is not None and self.health_warning(check) == warning:
            raise CombatStop(*warning)

    def record_boss_phase(self, frame):
        # The last slice of HP can drain entirely during a switch, a skill
        # or a liberation. Only a readable boss HUD may replace this baseline.
        if not self.single_encounter or not self.boss_fight or self.engaged_at is None or frame is None:
            return
        if not boss_visible(frame, in_combat=True) or objective_badge_pixels(frame) < 180:
            return
        if objective_pixels(frame) <= 450:
            return
        near_defeat = final_boss_phase(frame)
        if not near_defeat and self.last_boss_highlights is None:
            return
        if not self.ready(frame):
            return
        if not near_defeat:
            self.last_boss_highlights = None
            return
        self.last_boss_highlights = echo_highlights(frame)
        if self.initial_boss_highlights is not None:
            self.last_boss_highlights |= self.initial_boss_highlights

    def combat_frame(self):
        for attempt in range(self.layout_attempts):
            if attempt:
                self.sleep(0.12)
            frame = self.guarded_frame()
            if self.ready(frame):
                return frame
        self.check_settlement(frame)
        raise RuntimeError('Expected the default combat touch layout')

    def touch_hud(self, frame):
        if frame is None or frame.shape != (720, 1280, 3):
            return False
        # Bright hit effects can obscure the menu or sprint button. Require
        # the touch jump control and an independent, undimmed HUD anchor.
        jump = self.find_one('world_jump', frame=frame, threshold=0.75)
        if not jump:
            return False
        if self.bright_control(frame, 'world_terminal') or self.bright_control(frame, 'world_run'):
            return True
        # Water reflections reduce contrast behind both translucent icons.
        # Require all three bright anchors together for this weaker match.
        return (self.engaged_at is not None and jump.confidence >= 0.9
                and all(self.bright_control(frame, name, threshold=0.75) for name in ('world_terminal', 'world_run')))

    def ready(self, frame, *, observation=None):
        if not self.touch_hud(frame):
            return False
        if observation is None:
            return self.team(frame, reject_mismatch=True) is not None
        observation['rows'] = []
        return self.team(frame, reject_mismatch=True, rows=observation['rows']) is not None

    def controller_idle(self, frame):
        if frame is None or frame.shape != (720, 1280, 3):
            return False
        # RT can show a character-specific ability instead of sprint.
        controls = ('world_pad_run',) if self.find_one('world_pad_run', frame=frame) else ('pad_lb', 'pad_rt')
        if not all(self.bright_control(frame, name) for name in ('world_pad_menu', *controls)):
            return False
        return not self.find_one('world_jump', frame=frame) and not enemy_visible(frame, in_combat=True)

    def prepare_touch(self):
        frame = self.guarded_frame()
        if self.ready(frame):
            return frame
        if not self.controller_idle(frame):
            return self.combat_frame()
        # A controller reconnect moves the menu. Do not navigate after aggro
        # or tap the settings corner unless the terminal gear is visible.
        self.sleep(0.3)
        frame = self.observe()
        if not self.controller_idle(frame):
            raise RuntimeError('Controller layout no longer idle')
        self.click_box(self.find_one('world_pad_menu', frame=frame), raise_if_not_found=True, after_sleep=0.4)
        self.wait_page('terminal')
        frame = self.verified_frame('terminal')
        self.click_box(self.bright_control(frame, 'pad_settings_gear'), raise_if_not_found=True, after_sleep=1)
        frame = self.observe()
        if frame is None or not self.bright_control(frame, 'menu_close'):
            raise RuntimeError('Controller settings not confirmed')
        self.click_box(self.bright_control(frame, 'exit_controller'), raise_if_not_found=True, after_sleep=1)
        page = self.wait_page('world', 'terminal')
        if page == 'terminal':
            self.navigate('terminal', 'terminal_close', 'world')
        return self.combat_frame()

    def bright_control(self, frame, name, box=None, *, threshold=0):
        control = self.find_one(name, frame=frame, box=box, threshold=threshold)
        if control and np.mean(control.crop_frame(frame).min(axis=2) > 210) > 0.05:
            return control

    def recover_at_beacon(self):
        # Only the full-party defeat screen has a free revive. A reserve
        # portrait can open a consumable dialog and must never be used here.
        self.verify_target()
        frame = self.next_frame()
        if frame is None or frame.shape != (720, 1280, 3):
            raise RuntimeError('Missing recovery screen')
        if self.bright_control(frame, 'unconscious'):
            self.click_box(self.bright_control(frame, 'free_revive'), raise_if_not_found=True, after_sleep=1)
            self.wait_page('world')
            frame = self.verified_frame('world')
        if self.page(frame) != 'world' or not self.bright_control(frame, 'world_jump'):
            raise RuntimeError('Cannot open map from this layout')
        self.travel_to_nexus()

    def travel_to_nexus(self):
        self.click(126, 93, after_sleep=1)
        frame = self.observe()
        if frame is None or not self.bright_control(frame, 'map_compass') or not self.bright_control(frame, 'map_layers'):
            raise RuntimeError('World map not confirmed')
        nexus = self.bright_control(frame, 'map_nexus', Box(120, 92, 1040, 520))
        self.click_box(nexus, raise_if_not_found=True, after_sleep=1)
        frame = self.observe()
        if frame is None or not self.find_one('nexus_title', frame=frame):
            raise RuntimeError('Resonance Nexus not confirmed')
        self.click_box(self.bright_control(frame, 'fast_travel'), raise_if_not_found=True, after_sleep=1)
        until = monotonic() + 25
        while monotonic() < until:
            frame = self.observe()
            if self.ready(frame) and visible_hp(frame) > 150 and not self.health_warning(frame):
                return
            self.sleep(0.4)
        raise RuntimeError('Healing not confirmed')

    def target_visible(self, frame, *, in_combat):
        return enemy_visible(frame, in_combat=in_combat)

    def drops(self, frame, *, observation=None):
        # A boss can respawn on top of an uncollected Echo. Approaching
        # that Echo can reveal "Absorb" while the boss is still alive.
        absorb = self.find_one('absorb', frame=frame, box=Box(800, 160, 285, 325))
        if observation is not None:
            observation['absorb'] = bool(absorb)
            observation['marker'] = 'absent'
        if not self.boss_fight:
            return {'Echo appeared'} if absorb else set()
        # At the right edge the distance label becomes an arrow. The small
        # chest still matches on bright ground, with less contrast.
        # Markers behind the camera appear just above the bottom controls.
        marker = self.find_one('boss_drop', frame=frame, box=Box(170, 80, 940, 520), threshold=0.76)
        if marker:
            if observation is not None:
                observation.update(marker='direct', marker_x=marker.x, marker_y=marker.y,
                                   marker_score=round(marker.confidence, 6))
            return {'Boss reward appeared'}
        if absorb:
            # The translucent prompt can cover half the marker. Restore
            # contrast only under its blank panel (about 1/6 opacity of the
            # original scene over grey), keeping the full chest threshold.
            restored = frame.copy()
            x, y = absorb.x + absorb.width, absorb.y - 3
            panel = restored[y:y + 43, x:x + 160]
            panel[:] = cv2.addWeighted(panel, 6, panel, 0, -43 * 6)
            area = Box(x, y - 24, 160, 91)
            marker = self.find_one('boss_drop', frame=restored, box=area, threshold=0.76)
            if marker:
                if observation is not None:
                    observation.update(marker='restored', marker_x=marker.x, marker_y=marker.y,
                                       marker_score=round(marker.confidence, 6))
                return {'Boss reward appeared'}
        return set()

    def combat_drops(self, frame, *, observation=None):
        # Entry and target loss must use the same detector. Only a local
        # fallback needs a position key in addition to the drop category.
        if observation is None:
            return self.drops(frame), None
        return self.drops(frame, observation=observation), None

    def tracker_reward(self, frame):
        # Quest text can cover the lid. Only search just below that text
        # for the chest base and circular rim. Never mask the cached template
        # used by normal reward matching and farming.
        chest = self.executor.feature_set.get_feature_by_name(frame, 'boss_drop')
        return self.find_one('boss_drop', frame=frame, template=chest.mat[14:],
                             box=Box(170, 257, 135, 18), threshold=0.86)

    def action_frame(self, active, deadline, practice, entering=False, *, switching=False):
        # A transient occlusion must neither trigger more taps nor end a fight
        # immediately. Require two observations before engaging or resuming.
        seen = not entering
        locked = False
        started = monotonic()
        until = min(deadline, started + (12 if entering else self.target_loss_seconds))
        trace = self._victory_trace if self.boss_fight and self.engaged_at is not None and not practice else None
        if trace:
            trace.mark('window', active=active, switching=switching, budget_ms=round((until - started) * 1000),
                       baseline=self.last_boss_highlights)
        evidence, evidence_position = set(), None
        previous_observation = None
        echo = None
        previous = None
        frame = None
        while monotonic() < until:
            if self.engaged_at is None:
                frame = self.combat_frame()
            else:
                # A covered HUD breaks both target and drop evidence. Share
                # the target-loss window so flashes cannot prolong a fight.
                frame = self.guarded_frame()
                if not self.ready(frame):
                    if trace:
                        trace.mark('not_ready', baseline=self.last_boss_highlights, missing=frame is None)
                    seen = False
                    evidence, evidence_position = set(), None
                    echo = previous = None
                    self.sleep(0.12)
                    continue
            current, slots = self.team(frame)
            if current != active:
                raise RuntimeError('Unexpected active character')
            checked = monotonic()
            if checked >= until:
                if trace:
                    trace.mark('cutoff', baseline=self.last_boss_highlights)
                break
            if practice:
                # Practice bypasses enemy checks but still cannot switch
                # or issue attacks while Hiyuki's finisher is locked.
                if self.single_encounter and switch_locked(frame, active):
                    self.sleep(0.12)
                    continue
                return frame, slots
            visible = self.target_visible(frame, in_combat=not entering)
            if self.boss_fight and visible and not self.single_encounter:
                near_defeat = boss_visible(frame, in_combat=True) and final_boss_phase(frame)
                had_baseline = self.last_boss_highlights is not None
                self.last_boss_highlights = echo_highlights(frame) if near_defeat else None
                if trace:
                    trace.mark('target', frame, baseline=self.last_boss_highlights, had_baseline=had_baseline)
            if self.engaged_at is not None and not visible:
                # A pre-existing Echo, a single frame or an empty gauge is
                # insufficient. Require the same new drop on two clear frames.
                observation = {} if trace else None
                detected, position = self.combat_drops(frame, observation=observation)
                drops = detected - self.previous_drops
                confirmed = evidence & drops
                # Never pair a location-specific match with a different
                # position or a single ordinary marker.
                if confirmed and position == evidence_position:
                    # The winning frame exits before the loss trace is updated.
                    # Record both original matches without capturing another frame.
                    if trace:
                        with suppress(Exception):
                            pair = dict(window=trace.window, frames=[previous_observation, observation])
                            self.logger.info('Wanji reward confirmed ' + json.dumps(pair, separators=(',', ':')))
                    raise CombatStop('Victory', min(confirmed))
                evidence, evidence_position = drops, position
                previous_observation = observation
                # The chest marker can be off screen. Require the objective
                # to disappear and a new, stable silhouette across three frames.
                cleared = objective_cleared(frame) if self.single_encounter else objective_pixels(frame) < 80
                baseline = self.last_boss_highlights
                if baseline is None and self.liberation_highlights is not None and self.tracker_reward(frame):
                    baseline = self.liberation_highlights
                raw = triple = None
                if baseline is not None and cleared:
                    raw = echo_highlights(frame)
                    highlights = raw & ~baseline
                    if previous is not None:
                        overlap = highlights & previous
                        if echo is not None:
                            triple = int(np.count_nonzero(overlap & echo))
                            if triple > 1150:
                                raise CombatStop('Victory', 'Echo appeared')
                        echo = overlap
                    previous = highlights
                else:
                    echo = previous = None
                if trace:
                    trace.mark('lost', frame, baseline=baseline, raw=raw, remaining_ms=round((until - checked) * 1000),
                               cleared=bool(cleared), new_drop=bool(drops), triple=triple, **observation)
            else:
                self.liberation_highlights = None
                evidence, evidence_position = set(), None
                echo = previous = None
            locked = switching and self.switch_disabled(frame, active)
            if self.single_encounter and not switching:
                locked = switch_locked(frame, active)
            can_act = visible and not locked
            if can_act and seen:
                return frame, slots
            seen = can_act
            self.sleep(0.12)
        if self.engaged_at is not None and monotonic() < deadline:
            if not self.ready(frame):
                self.check_settlement(frame)
                raise CombatLayoutUnconfirmed('Expected the default combat touch layout')
            if enemy_visible(frame, in_combat=True):
                raise CombatStop('Unknown', 'Action still locked' if locked else 'No stable enemy health bar')
            if trace:
                trace.report(self.logger, self.previous_drops)
            raise CombatStop('Disengaged', 'Target lost without victory evidence')

    def switch_disabled(self, frame, active):
        if switch_locked(frame, active):
            return True
        # During knockback the portraits and attack button can remain lit
        # after HP stops falling. A dim skill without a timer is not a
        # recovery frame. Charged skills can legitimately hide their icon.
        switched = self.info.get('Confirmed switches', 0) > self._switches_at_start
        verified = self.single_encounter and self.engaged_at is not None and switched
        if not verified or STRATEGIES[active].skill_charge:
            return False
        return not icon_lit(frame, SKILL) and not skill_cooldown(frame)

    def switch_blocked(self, frame, active, slots):
        if self.switch_disabled(frame, active):
            return True
        # The missing portrait is only a hypothesis until the first switch.
        # A different hidden member may also be in a switch-locked form.
        return any(
            strategy.transformed(frame) for name, strategy in STRATEGIES.items() if name not in slots)

    def require_combat_time(self, deadline, duration):
        # A truncated hold can turn a charge into a different attack.
        if self.single_encounter and deadline is not None and monotonic() + duration > deadline:
            raise CombatStop('Timeout', 'Combat time limit')

    def dodge(self, touch, active, deadline):
        # Explicit control test only until a reliable enemy wind-up is known.
        # A character action can replace the sprint button at the same point.
        if not self.single_encounter:
            return False
        frame = self.guarded_frame()
        if not self.ready(frame):
            return False
        current, slots = self.team(frame)
        if current != active or self.switch_blocked(frame, active, slots):
            return False
        if self.engaged_at is not None and not self.target_visible(frame, in_combat=True):
            return False
        if not self.bright_control(frame, 'world_run') or pressed(frame, DODGE, 46):
            return False
        self.require_combat_time(deadline, 0.09)
        with touch.finger(1, *DODGE):
            touch.hold(0.09)
            feedback = touch.capture.get_frame()
        if self.check_frame(feedback) is None or not pressed(feedback, DODGE, 46):
            raise CombatInputUnconfirmed('Dodge unconfirmed, stopping without retry')
        self.info_add('Confirmed combat inputs')
        self.info_add('Confirmed dodges')
        return True

    def change_character(self, touch, slot, active, expected, deadline, practice, *, before=None):
        trace = _SwitchTrace() if self.trace_switch_failures else None
        try:
            return self._change_character(touch, slot, active, expected, deadline, practice, before, trace)
        except Exception as error:
            outcome = error.outcome if isinstance(error, CombatStop) else type(error).__name__
            if trace and outcome != 'Victory':
                # A log failure must never replace a stop or prevent retreat. Task
                # log_warning also writes to the run report, which must stay unchanged.
                with suppress(Exception):
                    trace.mark('exit', outcome=outcome)
                    events = json.dumps(trace.events, separators=(',', ':'))
                    self.logger.warning(f'Switch {active}->{expected} row={slot} xy=(1173,{TEAM_Y[slot]}) {events}')
            raise

    def _change_character(self, touch, slot, active, expected, deadline, practice, before, trace):
        for attempt in range(2):
            intro = False
            if self.single_encounter and not practice and before is not None:
                energy = concerto(before)
                prompt = intro_prompt(before, slot)
                intro = energy is Energy.READY and prompt is Energy.READY
                self.log_info(f'{active} -> {expected}: concerto={energy.name}, intro={prompt.name}')
            self.require_combat_time(deadline, 1.18)
            if trace:
                trace.mark('tap', attempt=attempt + 1)
            with touch.finger(1, 1173, TEAM_Y[slot]):
                if trace:
                    trace.mark('down')
                touch.hold(0.08)
            if trace:
                # Context exit is not proof of native release or game acceptance.
                trace.mark('up_context_exit')
            self.sleep(1.1)
            # A hit can cancel switching. Only retry once after observing
            # the same living team, target slot and enemy on consecutive
            # frames. A missing portrait or delayed switch must not be tapped.
            unchanged = 0
            waiting_for_recovery = False
            previous_hp = None
            previous_frame = None
            echo_stunned = False
            can_retry = not practice and attempt == 0
            for sample in range(18):
                need_more_frames = waiting_for_recovery and unchanged < 3 and monotonic() < deadline
                if sample >= 6 and not need_more_frames:
                    break
                self.require_combat_time(deadline, 0.1)
                self.sleep(0.1)
                frame = self.guarded_frame()
                if trace:
                    observation = trace.mark('sample', n=sample + 1)
                    ready = self.ready(frame, observation=observation)
                else:
                    ready = self.ready(frame)
                if not ready:
                    unchanged = 0
                    if trace:
                        observation.update(layout='unconfirmed' if frame is not None else 'no_frame', stable=unchanged)
                    previous_frame = None
                    continue
                current, slots = self.team(frame)
                if trace:
                    observation.update(current=current, row=slots.get(expected))
                if current == expected:
                    # Both distinct reserves belong to the selected trio. With
                    # the target missing they must be the outgoing and untouched members.
                    self.info_add('Confirmed switches')
                    if intro:
                        self.info_add('Intro opportunities')
                        # An incoming character with a full gauge can light
                        # both portraits again. In that case leave it unproved.
                        cleared = all(intro_prompt(frame, row) is Energy.NOT_READY for row in slots.values())
                        if cleared and concerto(frame) is Energy.NOT_READY:
                            self.info_add('Confirmed intros')
                    return
                if current != active or slots[expected] != slot:
                    raise RuntimeError('Unexpected team while switching')
                # Multi-hit knockback can leave every icon lit. A fresh HP
                # loss invalidates the stable frames collected before the hit.
                hp = visible_hp(frame)
                took_hit = previous_hp is not None and 12 <= hp <= previous_hp - 5
                previous_hp = hp
                # A skill on cooldown masks hit stun. A newly disabled Echo
                # and red damage trail invalidate the retry even on a small hit.
                if can_retry and self.single_encounter and not skill_cooldown(frame, ECHO):
                    if icon_lit(frame, ECHO):
                        echo_stunned = False
                    elif previous_frame is not None:
                        was_ready = icon_lit(previous_frame, ECHO) and not skill_cooldown(previous_frame, ECHO)
                        if was_ready and fresh_damage_trail(previous_frame, frame):
                            echo_stunned = True
                previous_frame = frame
                blocked = can_retry and self.switch_blocked(frame, active, slots)
                if trace:
                    observation.update(hp=round(float(hp), 2), hit=bool(took_hit),
                                       blocked=bool(blocked) if can_retry else None)
                if can_retry and (blocked or took_hit or echo_stunned):
                    waiting_for_recovery = True
                    unchanged = 0
                    if trace:
                        observation.update(recovery=True, stable=unchanged)
                    continue
                visible = self.target_visible(frame, in_combat=True)
                unchanged = unchanged + 1 if visible else 0
                if trace:
                    observation.update(target=bool(visible), stable=unchanged)
            if practice or unchanged < 3:
                if trace:
                    trace.mark('practice' if practice else 'unstable')
                break
            if monotonic() >= deadline:
                if trace:
                    trace.mark('deadline')
                break
            if trace:
                trace.mark('retry' if can_retry else 'attempt_limit', stable=unchanged)
            # The first tap failed. The recovered HUD may offer a different intro.
            before = frame
        # A delayed hit can kill the target during a switch. Observe the
        # outcome without another tap. A returning enemy still cannot prove
        # that the switch succeeded.
        if not self.ready(frame):
            if trace:
                trace.mark('check_settlement')
            self.check_settlement(frame)
        elif self.engaged_at is not None and not enemy_visible(frame, in_combat=True):
            if trace:
                trace.mark('target_lost')
            if not self.action_frame(active, deadline, practice):
                raise CombatStop('Timeout', 'Combat time limit')
        raise CombatInputUnconfirmed('Character switch unconfirmed')

    def cast_liberation(self, touch, active, deadline, *, finisher=False):
        # A finisher may skip the low-HP phase entirely. In that case an
        # Echo alone is insufficient: also require a new partial chest on
        # every clear post-cast frame, and disarm if the enemy returns.
        before = self.last_frame
        trace = self._victory_trace if self.boss_fight and self.engaged_at is not None else None
        if trace:
            trace.mark('liberation_before', before, active=active, finisher=bool(finisher),
                       baseline=self.last_boss_highlights)
        highlights = None
        if self.single_encounter and self.boss_fight and before is not None and not self.previous_drops:
            tracked = boss_visible(before, in_combat=True) and objective_badge_pixels(before) >= 180
            if tracked and objective_pixels(before) > 450 and not self.tracker_reward(before):
                highlights = echo_highlights(before)
                if self.initial_boss_highlights is not None:
                    highlights |= self.initial_boss_highlights
        duration = 0.75 if finisher else 0.12
        self.require_combat_time(deadline, duration + 0.6)
        with touch.finger(1, *LIBERATION):
            touch.hold(duration)
        # The cutscene hides the whole HUD. Do not interpret it as a lost
        # enemy or send more input before the same character returns.
        strategy = STRATEGIES[active]
        # Hiyuki's finisher can obscure a reserve for over eight seconds.
        # Allow two clear observations after the portraits return.
        timeout = 10 if self.single_encounter and finisher else strategy.liberation_timeout
        until = min(deadline, monotonic() + timeout)
        self.sleep(0.6)
        recovered = False
        watch_reward = (self.single_encounter and self.boss_fight and self.engaged_at is not None
                        and not self.previous_drops)
        reward_seen = False
        while monotonic() < until:
            frame = self.guarded_frame()
            ready = self.ready(frame)
            if trace:
                trace.mark('liberation_sample', frame, ready=bool(ready), baseline=self.last_boss_highlights)
            if ready:
                if self.team(frame)[0] != active:
                    raise RuntimeError('Unexpected active character after liberation')
                if highlights is not None and boss_visible(frame, in_combat=True):
                    if self.tracker_reward(frame):
                        highlights = None
                    else:
                        highlights |= echo_highlights(frame)
                advanced = not finisher and strategy.second_stage(frame)
                spent = not liberation_ready(frame)
                if self.single_encounter and spent:
                    spent = skill_cooldown(frame, LIBERATION) or resonance(frame) is Energy.NOT_READY
                spent = advanced or spent
                confirmed = spent and recovered
                if confirmed:
                    self.liberation_highlights = highlights
                    if trace:
                        trace.mark('liberation_confirmed', baseline=self.last_boss_highlights)
                    self.info_add('Confirmed combat inputs')
                    self.info_add('Confirmed liberations')
                # A new chest can prove victory even when glare hides the
                # cooldown. Count a simultaneous confirmed cast first.
                if watch_reward:
                    reward = (not self.target_visible(frame, in_combat=True)
                              and 'Boss reward appeared' in self.drops(frame))
                    if reward and reward_seen:
                        raise CombatStop('Victory', 'Boss reward appeared')
                    reward_seen = reward
                if confirmed:
                    return
                recovered = spent
            else:
                recovered = False
                reward_seen = False
            self.sleep(0.12)
        if monotonic() < deadline:
            self.check_settlement(self.last_frame)
            raise CombatInputUnconfirmed('Liberation unconfirmed, stopping without retry')

    def wait_for_skill_feedback(self, active, before, frame, deadline, dimmed=None):
        # A cooldown can arrive after the contact ripple has already faded.
        # Keep observing the same cast without extending or repeating the tap.
        strategy = STRATEGIES[active]
        start_hp = visible_hp(before)
        start = monotonic()
        until = min(deadline, start + 0.6)
        # The whole hit stun can fit inside the initial ripple check.
        # Validate the saved sample after releasing the finger.
        disabled = (dimmed is not None and self.ready(dimmed) and self.team(dimmed)[0] == active
                    and enemy_visible(dimmed, in_combat=True))
        finisher_locked = disabled and switch_locked(dimmed, active)
        damaged = disabled and 12 <= visible_hp(dimmed) <= start_hp - 10
        # Simultaneous loss of both lit controls and a fresh damage trail
        # distinguish stagger from a fading skill icon or an Echo cooldown.
        def staggered(reference, sample):
            return (self.single_encounter and icon_lit(reference, ECHO) and not skill_cooldown(reference, ECHO)
                    and not icon_lit(sample, ECHO) and not skill_cooldown(sample, ECHO)
                    and fresh_damage_trail(reference, sample))

        both_disabled = disabled and staggered(before, dimmed)
        recovery_limit = min(deadline, start + 2.5)
        if disabled:
            until = recovery_limit
        recovery_frame = None
        while monotonic() < until:
            if not self.ready(frame):
                recovery_frame = None
                self.sleep(0.08)
                frame = self.guarded_frame()
                continue
            if self.team(frame)[0] != active:
                break
            if skill_cooldown(frame):
                return 'confirmed'
            # Healing or a hit just before the tap can mask the HP loss.
            # Hiyuki's violet finisher provides an independent lock signal
            # only if it dims with the skill and recovers in the same phase.
            if not enemy_visible(frame, in_combat=True):
                recovery_frame = None
            elif not strategy.skill_charge and not icon_lit(frame, SKILL):
                disabled = True
                damaged = damaged or 12 <= visible_hp(frame) <= start_hp - 10
                both_disabled = both_disabled or staggered(before, frame)
                finisher_locked = finisher_locked or switch_locked(frame, active)
                # A second hit can interrupt the two-frame recovery check.
                # Keep the cap relative to the original cast even under repeated hits.
                if recovery_frame is not None and staggered(recovery_frame, frame):
                    recovery_limit = min(deadline, start + 5)
                recovery_frame = None
                until = recovery_limit
            elif disabled:
                # A healing tick can partially refill the bar during knockback.
                lost_hp = 12 <= visible_hp(frame) <= start_hp - (5 if damaged else 10)
                unlocked = finisher_locked and strategy.second_stage(frame) and icon_lit(frame, LIBERATION)
                echo_restored = both_disabled and icon_lit(frame, ECHO) and not skill_cooldown(frame, ECHO)
                ready = (lost_hp or unlocked or echo_restored) and not switch_locked(frame, active)
                if ready and recovery_frame is not None:
                    return 'interrupted'
                recovery_frame = frame if ready else None
            self.sleep(0.08)
            frame = self.guarded_frame()
        # A final hit can remove the enemy before the timer is readable.
        # Observe settlement without counting the cast or sending another tap.
        if self.single_encounter and self.engaged_at is not None and self.ready(frame):
            if self.team(frame)[0] == active and not self.target_visible(frame, in_combat=True):
                if not self.action_frame(active, deadline, False):
                    raise CombatStop('Timeout', 'Combat time limit')
        return 'unconfirmed'

    def use_button(self, touch, button, active, *, heavy=False, before=None, deadline=None, in_combo=False):
        radius = 51 if button == ATTACK else 38

        def confirmed(frame):
            if pressed(frame, button, radius) or touch_pulse(frame, button):
                return True
            return button != ATTACK and skill_cooldown(frame, button)

        strategy = STRATEGIES[active]
        charging = button == SKILL and strategy.skill_charge > 0
        enhanced = self.single_encounter and heavy and strategy.heavy_prompt is not None and before is not None
        stale_pulse = enhanced and touch_pulse(before, button)
        contact = False
        charge_duration = strategy.skill_charge if charging else 0.48
        if charging or heavy:
            self.require_combat_time(deadline, charge_duration + 0.08)
        with touch.finger(1, *button):
            if charging or heavy:
                # A hit can obscure the portraits during Lucilla's charge.
                # Confirm the original contact, never repeat it on recovery.
                # The cyan prompt covers the gold ring. Sample the initial
                # ripple earlier, before the expanding circle leaves the HUD.
                delays = (0.04, 0.04) if enhanced else (0.08,)
                for delay in (*delays, 0.04, 0.04, 0.06, 0.1, 0.1):
                    self.require_combat_time(deadline, delay)
                    touch.hold(delay)
                    frame = touch.capture.get_frame()
                    if frame is None or frame.shape != (720, 1280, 3):
                        continue
                    if stale_pulse:
                        stale_pulse = touch_pulse(frame, button)
                        continue
                    if confirmed(frame):
                        contact = True
                        self.require_combat_time(deadline, charge_duration)
                        touch.hold(charge_duration)
                        if enhanced and self.engaged_at is not None:
                            # The intro animation can consume the initial hold.
                            # Follow the prompt on this contact only, without
                            # waiting on the task queue while a finger is down.
                            until = min(deadline, monotonic() + 1.5)
                            while monotonic() < until:
                                held = self.check_frame(touch.capture.get_frame())
                                if held is None or not strategy.heavy_prompt(held) or not self.ready(held):
                                    break
                                if self.team(held)[0] != active or self.health_warning(held) or switch_locked(held, active):
                                    break
                                if not self.target_visible(held, in_combat=True) or monotonic() + 0.08 > until:
                                    break
                                touch.hold(0.08)
                        break
            else:
                # Feedback can arrive after release. Extending the press to
                # wait for a cloud frame can turn a basic attack into a heavy.
                # The outer ripple can fade before release at 60 fps.
                # Sample it during the same short tap, never replay a tap.
                touch.hold(0.06)
                early = touch.capture.get_frame()
                touch.hold(0.05)
                frame = touch.capture.get_frame()
        if (charging or heavy) and not contact:
            self.check_frame(frame)
            # A missed prompt contact cannot be proved by its disappearance.
            # Abandon this chain only on a stable HUD. The next action_frame
            # must still verify the switch lock, target and combat deadline.
            if enhanced and deadline is not None:
                for _ in range(2):
                    if monotonic() >= deadline:
                        raise CombatStop('Timeout', 'Combat time limit')
                    check = self.guarded_frame()
                    if not self.ready(check) or self.team(check)[0] != active:
                        raise CombatInputUnconfirmed(f'{active} charge unconfirmed')
                    self.sleep(0.08)
                self.log_info(f'{active} charge feedback lost, ending combo without retry')
                return False
            raise CombatInputUnconfirmed(f'{active} charge unconfirmed')
        if not charging and not heavy:
            # Only look for the ring/cooldown here. The HUD can animate away
            # during an attack. action_frame revalidates it before any input.
            dimmed = None
            check_echo = self.single_encounter and button == ECHO and before is not None and not bright_echo_timer(before)
            timer_seen = False
            for attempt in range(10):
                if attempt >= 2:
                    self.sleep(0.025)
                    frame = self.next_frame()
                sample = early if attempt == 0 else frame
                if sample is not None and sample.shape == (720, 1280, 3):
                    self.record_boss_phase(sample)
                    if confirmed(sample):
                        break
                    if check_echo:
                        visible = bright_echo_timer(sample)
                        if timer_seen and visible:
                            break
                        timer_seen = visible
                    if button == SKILL and before is not None and not icon_lit(sample, SKILL):
                        dimmed = sample
                else:
                    timer_seen = False
            else:
                self.check_frame(frame)
                feedback = 'unconfirmed'
                if button == SKILL and before is not None and deadline is not None:
                    feedback = self.wait_for_skill_feedback(active, before, frame, deadline, dimmed)
                if feedback == 'interrupted':
                    self.log_info(f'{active} skill interrupted, skipping without retry')
                    return
                if button == ATTACK and in_combo and feedback == 'unconfirmed':
                    # A previous attack's fading ripple can overlap this tap.
                    # End the chain without counting or replaying the missed
                    # contact. Never continue on a changed or obscured HUD.
                    for _ in range(2):
                        check = self.guarded_frame()
                        if not self.ready(check) or self.team(check)[0] != active:
                            raise RuntimeError('Attack chain interrupted on unknown layout')
                        if monotonic() >= deadline or not enemy_visible(check, in_combat=True):
                            break
                        self.sleep(0.08)
                    self.log_info('Attack feedback lost, ending combo without retry')
                    return False
                if feedback != 'confirmed':
                    raise CombatInputUnconfirmed(f'{active} touch unconfirmed at {button}')
        self.info_add('Confirmed combat inputs')
        if self.single_encounter and heavy:
            self.info_add('Confirmed form attacks' if strategy.transformation else 'Confirmed heavy attacks')
        if heavy and strategy.heavy_prompt is not None:
            # The cyan prompt can outlast the charge. Do not issue another
            # hold for the same prompt, even when the contact ring has faded.
            prompt_timeout = 3 if enhanced else 1.5
            until = min(deadline, monotonic() + prompt_timeout)
            while monotonic() < until:
                frame = self.guarded_frame()
                if self.ready(frame):
                    if self.team(frame)[0] != active:
                        raise RuntimeError('Unexpected active character after heavy attack')
                    if not strategy.heavy_prompt(frame):
                        return
                    if not enemy_visible(frame, in_combat=True):
                        return False if enhanced else None
                self.sleep(0.08)
            return False
        if button != ATTACK:
            self.require_combat_time(deadline, 0.65)
            self.sleep(0.65)

    def finish_transformation(self, touch, state, deadline, practice, *, active=None):
        # Recheck the enemy and the transformation between short holds.
        # Never switch blindly when the form or combat timer expires.
        if active is None:
            active, _ = self.team(state[0])
        strategy = STRATEGIES[active]
        if strategy.transformation is None:
            return state
        until = min(deadline, monotonic() + 16)
        while state and strategy.transformed(state[0]):
            if monotonic() >= until:
                raise CombatStop('Timeout', 'Transformation timed out')
            self.use_button(touch, ATTACK, active, heavy=True, deadline=until)
            state = self.action_frame(active, until, practice)
        return state

    def prepare_first_switch(self, touch, state, active, deadline, practice):
        # Only legacy fixed-team farming finishes Lucilla's known form on
        # entry. Remove this path once both farm cards bind a team per run.
        if self._run_team is None and not self.single_encounter:
            return self.finish_transformation(touch, state, deadline, practice, active=active)
        # Wait out a transformation without attacking as the unverified member.
        until = min(deadline, monotonic() + 16)
        while state and self.switch_blocked(state[0], active, state[1]):
            if monotonic() >= until:
                raise CombatStop('Timeout', 'Transformation timed out')
            self.sleep(0.12)
            state = self.action_frame(active, until, practice, switching=True)
        if not state:
            raise CombatStop('Timeout', 'Transformation timed out')
        return state

    def run(self, *, team=None):
        self.report = None
        self.info_clear()
        settings = dict(self.config)
        if not self.single_encounter and team is None:
            return self._run_encounter(settings)
        with self.use_team(configured_team(settings) if team is None else team):
            return self._run_encounter(settings)

    def _run_encounter(self, settings):
        for key in ('Confirmed switches', 'Confirmed combat inputs', 'Confirmed liberations', 'Completed rotations'):
            self.info_set(key, 0)
        if self.single_encounter:
            for key in ('Intro opportunities', 'Confirmed intros', 'Confirmed heavy attacks',
                        'Confirmed form attacks', 'Confirmed dodges'):
                self.info_set(key, 0)
        practice = settings.get('Practice one rotation') is True
        outcome, reason = 'Unknown', 'Combat interrupted'
        try:
            outcome, reason = self.fight(MuMuTouch(self.executor), practice, settings=settings)
        except CombatStop as stop:
            outcome, reason = stop.outcome, str(stop)
        except Exception as error:
            reason = str(error) or type(error).__name__
            raise
        finally:
            elapsed = 0 if self.engaged_at is None else round(monotonic() - self.engaged_at, 1)
            self.info_set('Combat result', outcome)
            self.info_set('End reason', reason)
            self.info_set('Combat time (s)', elapsed)
            if not practice or outcome != 'Unknown':
                self.report = dict(self.info)
            if self.last_frame is not None and outcome not in ('Practice complete', 'No encounter'):
                self.screenshot('combat_' + outcome.replace(' ', '_'), frame=self.last_frame)
            self.last_frame = None

        if not practice and outcome in ('Low HP', 'Death') and settings.get('Recover at beacon') is True:
            self.info_set('Beacon recovery', 'Unconfirmed')
            try:
                self.recover_at_beacon()
                self.info_set('Beacon recovery', 'Confirmed')
            finally:
                self.report = dict(self.info)
                self.last_frame = None
        return self.report

    def fight(self, touch, practice, *, settings=None):
        self.reset_encounter()
        if settings is None:
            settings = self.config
        use_code = type(self) is AndroidAutoCombatTask and settings.get('Use cloud Android team code') is True
        if use_code and self.executor.config.get('client', 'cloud') != 'cloud':
            raise ValueError('Team code requires cloud Android')
        use_liberation = not practice and settings.get('Use Liberation', True) is True
        if use_code:
            from src.combat.AndroidCodeRotation import AndroidCodeRotation
            from src.combat.android_char import load_characters

            # Even switching from controller mode sends input. Check the entire
            # package first, then reacquire the HUD after module initialization.
            self.verify_target()
            code = AndroidCodeRotation(self, touch, practice, use_liberation)
            with load_characters(self.lineup.slots, code.request) as members:
                return self._fight(touch, practice, use_liberation, code, members)
        return self._fight(touch, practice, use_liberation)

    def _fight(self, touch, practice, use_liberation, code=None, members=None):
        rotation = self.lineup.rotation
        active, _ = self.team(self.combat_frame() if practice else self.prepare_touch())
        start = active
        deadline = monotonic() + self.combat_seconds
        state = self.action_frame(active, deadline, practice, entering=True, switching=True)
        if not state:
            return 'No encounter', 'No stable enemy health bar'
        if not practice:
            self.engaged_at = monotonic()
            self.boss_fight = boss_visible(state[0])
            self.previous_drops, _ = self.combat_drops(state[0])
            if self.single_encounter and self.boss_fight:
                self.initial_boss_highlights = echo_highlights(state[0])
                if self.tracker_reward(state[0]):
                    self.previous_drops.add('Covered boss reward')
                self.record_boss_phase(state[0])
        state = self.prepare_first_switch(touch, state, active, deadline, practice)
        if code is not None:
            return code.run(members, active, state, deadline)
        rotation_complete = True
        pending_heavy = set()
        while state:
            # Observe the previously hidden third portrait before attacking.
            before, slots = state
            target = next_member(rotation, active)
            self.change_character(touch, slots[target], active, target, deadline, practice, before=before)
            active = target
            strategy = STRATEGIES[active]
            buttons = strategy.buttons(use_liberation)
            for index in range(len(buttons)):
                state = self.action_frame(active, deadline, practice)
                if not state:
                    break
                frame, _ = state
                if strategy.transformed(frame):
                    state = self.finish_transformation(touch, state, deadline, practice, active=active)
                    break
                # A missed touch or a long prompt can outlive the chain.
                # Seeing another character's HUD never clears this latch.
                if active in pending_heavy and not strategy.heavy_prompt(frame):
                    pending_heavy.remove(active)
                energy_ready = True
                if self.single_encounter and buttons[index] == LIBERATION:
                    energy = resonance(frame)
                    self.log_info(f'{active}: resonance={energy.name}')
                    energy_ready = energy is Energy.READY
                action = strategy.action(frame, buttons, index, practice, resonance_ready=energy_ready)
                if action is None:
                    continue
                if action.button == LIBERATION:
                    self.cast_liberation(touch, active, deadline, finisher=action.finisher)
                    continue
                # A persistent prompt consumes only the charge. On a later
                # visit keep the scheduled short attacks and final cast check.
                heavy = action.heavy and active not in pending_heavy
                self.require_combat_time(deadline, 0.11)
                confirmed = self.use_button(touch, action.button, active, heavy=heavy,
                                            before=None if practice else frame, deadline=deadline,
                                            in_combo=action.in_combo)
                if confirmed is False:
                    if self.single_encounter and heavy:
                        pending_heavy.add(active)
                    rotation_complete = False
                    break
            if not state:
                break
            if active == start:
                current, _ = self.team(self.combat_frame())
                if current != start:
                    raise RuntimeError('Original character not confirmed')
                if rotation_complete:
                    self.info_add('Completed rotations')
                rotation_complete = True
                if practice:
                    return 'Practice complete', 'Original character restored'
            state = self.action_frame(active, deadline, practice, switching=True)
            # A form can start after the last action. Only the now-verified
            # character may attack in it, and switching must await its end.
            if self.single_encounter and state and strategy.transformed(state[0]):
                state = self.finish_transformation(touch, state, deadline, practice, active=active)
        return 'Timeout', 'Combat time limit'


class AndroidFarmCombatTask(AndroidAutoCombatTask):
    # Farming keeps its own action feedback, target and victory rules for both teams.
    single_encounter = False

    def can_skip_input(self, frame):
        return self.target_visible(frame, in_combat=True)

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
                if monotonic() >= deadline or not self.can_skip_input(frame):
                    raise
            self.skipped_inputs += 1
            self.log_info(f'{active} input unconfirmed at {button}, ending rotation without retry')
            return False
