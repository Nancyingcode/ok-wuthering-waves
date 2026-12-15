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


class CombatStop(RuntimeError):
    def __init__(self, outcome, reason):
        super().__init__(reason)
        self.outcome = outcome


class CombatInputUnconfirmed(RuntimeError):
    """Do not replay the input. A farm task can retreat to a beacon instead."""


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


def switch_locked(frame, active):
    # A violet finisher normally has a white glyph. During hit stun the
    # glyph dims while the portraits and even the attack button stay lit.
    return active == 'hiyuki' and hiyuki_second_stage(frame) and not icon_lit(frame, LIBERATION)


def visible_hp(frame):
    # Average across the bar because the HP digits obscure part of its fill.
    health = frame[677:684, 537:735]
    return np.count_nonzero(health.min(axis=2) > 185) / len(health)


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


def final_boss_phase(frame):
    # Only use the Echo fallback after observing both the active objective
    # and the last part of the health bar. A reset also hides the objective.
    fill = frame[40:43, 455:834, 2]
    return objective_pixels(frame) > 450 and np.mean(fill > 212) < 0.2


class AndroidAutoCombatTask(AndroidCombatBase):
    # Landing and switching can briefly obscure the jump icon or portraits.
    layout_attempts = 9
    target_loss_seconds = 5
    combat_seconds = 90

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Fixed team auto combat'
        self.description = ('Hiyuki, Lucilla and Suisui. Use IPC and touch controls. '
                            'Wait for an enemy health bar and fight one encounter.')
        self.default_config = {'Practice one rotation': False, 'Use Liberation': True, 'Recover at beacon': False}
        self.config_description = {
            'Practice one rotation': 'Use skills and switch back once without requiring an enemy.',
            'Recover at beacon': 'On low HP or defeat, travel once to a visible Resonance Nexus and stop.',
        }
        self.last_frame = None
        self.engaged_at = None
        self.boss_fight = False
        self.last_boss_highlights = None
        self.previous_drops = set()

    def team(self, frame, *, check_health=True):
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
            if check_health and self.reserve_health(frame, y) == 'empty':
                return None
            slots[matches[0]] = slot
        active, = NEXT_MEMBER.keys() - slots.keys()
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
            return frame
        # Hits briefly cover reserve bars. Discard the suspect frame even
        # if the next sample clears it, including during a switch retry.
        self.sleep(0.12)
        check = self.observe()
        if check is not None and self.health_warning(check) == warning:
            raise CombatStop(*warning)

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

    def ready(self, frame):
        return self.touch_hud(frame) and self.team(frame) is not None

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

    def drops(self, frame):
        # A boss can respawn on top of an uncollected Echo. Approaching
        # that Echo can reveal "Absorb" while the boss is still alive.
        absorb = self.find_one('absorb', frame=frame, box=Box(800, 160, 285, 325))
        if not self.boss_fight:
            return {'Echo appeared'} if absorb else set()
        # At the right edge the distance label becomes an arrow. The small
        # chest still matches on bright ground, with less contrast.
        # Markers behind the camera appear just above the bottom controls.
        if self.find_one('boss_drop', frame=frame, box=Box(170, 80, 940, 520), threshold=0.76):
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
            if self.find_one('boss_drop', frame=restored, box=area, threshold=0.76):
                return {'Boss reward appeared'}
        return set()

    def action_frame(self, active, deadline, practice, entering=False, *, switching=False):
        # A transient occlusion must neither trigger more taps nor end a fight
        # immediately. Require two observations before engaging or resuming.
        seen = not entering
        until = min(deadline, monotonic() + (12 if entering else self.target_loss_seconds))
        evidence = set()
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
                    seen = False
                    evidence.clear()
                    echo = previous = None
                    self.sleep(0.12)
                    continue
            current, slots = self.team(frame)
            if current != active:
                raise RuntimeError('Unexpected active character')
            if monotonic() >= until:
                break
            if practice:
                return frame, slots
            visible = self.target_visible(frame, in_combat=not entering)
            if self.boss_fight and visible:
                near_defeat = boss_visible(frame, in_combat=True) and final_boss_phase(frame)
                self.last_boss_highlights = echo_highlights(frame) if near_defeat else None
            if self.engaged_at is not None and not visible:
                # A pre-existing Echo, a single frame or an empty gauge is
                # insufficient. Require the same new drop on two clear frames.
                drops = self.drops(frame) - self.previous_drops
                confirmed = evidence & drops
                if confirmed:
                    raise CombatStop('Victory', min(confirmed))
                evidence = drops
                # The chest marker can be off screen. Require the objective
                # to disappear and a new, stable silhouette across three frames.
                if self.last_boss_highlights is not None and objective_pixels(frame) < 80:
                    highlights = echo_highlights(frame) & ~self.last_boss_highlights
                    if previous is not None:
                        overlap = highlights & previous
                        if echo is not None and np.count_nonzero(overlap & echo) > 1150:
                            raise CombatStop('Victory', 'Echo appeared')
                        echo = overlap
                    previous = highlights
                else:
                    echo = previous = None
            else:
                evidence.clear()
                echo = previous = None
            can_act = visible and not (switching and switch_locked(frame, active))
            if can_act and seen:
                return frame, slots
            seen = can_act
            self.sleep(0.12)
        if self.engaged_at is not None and monotonic() < deadline:
            if not self.ready(frame):
                self.check_settlement(frame)
                raise RuntimeError('Expected the default combat touch layout')
            if enemy_visible(frame, in_combat=True):
                locked = switching and switch_locked(frame, active)
                raise CombatStop('Unknown', 'Action still locked' if locked else 'No stable enemy health bar')
            raise CombatStop('Disengaged', 'Target lost without victory evidence')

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
            previous_hp = None
            for sample in range(18):
                need_more_frames = waiting_for_recovery and unchanged < 3 and monotonic() < deadline
                if sample >= 6 and not need_more_frames:
                    break
                self.sleep(0.1)
                frame = self.guarded_frame()
                if not self.ready(frame):
                    unchanged = 0
                    continue
                current, slots = self.team(frame)
                if current == expected:
                    self.info_add('Confirmed switches')
                    return
                if current != active or slots[expected] != slot:
                    raise RuntimeError('Unexpected team while switching')
                # Multi-hit knockback can leave every icon lit. A fresh HP
                # loss invalidates the stable frames collected before the hit.
                hp = visible_hp(frame)
                took_hit = previous_hp is not None and 12 <= hp <= previous_hp - 5
                previous_hp = hp
                if not practice and attempt == 0 and (switch_locked(frame, active) or took_hit):
                    waiting_for_recovery = True
                    unchanged = 0
                    continue
                unchanged = unchanged + 1 if self.target_visible(frame, in_combat=True) else 0
            if practice or unchanged < 3 or monotonic() >= deadline:
                break
        # A delayed hit can kill the target during a switch. Observe the
        # outcome without another tap. A returning enemy still cannot prove
        # that the switch succeeded.
        if not self.ready(frame):
            self.check_settlement(frame)
        elif self.engaged_at is not None and not enemy_visible(frame, in_combat=True):
            if not self.action_frame(active, deadline, practice):
                raise CombatStop('Timeout', 'Combat time limit')
        raise CombatInputUnconfirmed('Character switch unconfirmed')

    def cast_liberation(self, touch, active, deadline, *, finisher=False):
        with touch.finger(1, *LIBERATION):
            touch.hold(0.75 if finisher else 0.12)
        # The cutscene hides the whole HUD. Do not interpret it as a lost
        # enemy or send more input before the same character returns.
        until = min(deadline, monotonic() + (22 if active == 'lucilla' else 8))
        self.sleep(0.6)
        recovered = False
        while monotonic() < until:
            frame = self.guarded_frame()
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
            self.check_settlement(self.last_frame)
            raise CombatInputUnconfirmed('Liberation unconfirmed, stopping without retry')

    def wait_for_skill_feedback(self, active, before, frame, deadline, dimmed=None):
        # A cooldown can arrive after the contact ripple has already faded.
        # Keep observing the same cast without extending or repeating the tap.
        start_hp = visible_hp(before)
        start = monotonic()
        until = min(deadline, start + 0.6)
        # The whole hit stun can fit inside the initial ripple check.
        # Validate the saved sample after releasing the finger.
        disabled = (dimmed is not None and self.ready(dimmed) and self.team(dimmed)[0] == active
                    and enemy_visible(dimmed, in_combat=True))
        finisher_locked = disabled and switch_locked(dimmed, active)
        damaged = disabled and 12 <= visible_hp(dimmed) <= start_hp - 10
        if disabled:
            until = min(deadline, start + 2.5)
        recovered = False
        while monotonic() < until:
            if not self.ready(frame):
                recovered = False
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
                recovered = False
            elif active in ('hiyuki', 'suisui') and not icon_lit(frame, SKILL):
                disabled = True
                damaged = damaged or 12 <= visible_hp(frame) <= start_hp - 10
                finisher_locked = finisher_locked or switch_locked(frame, active)
                recovered = False
                until = min(deadline, start + 2.5)
            elif disabled:
                # A healing tick can partially refill the bar during knockback.
                lost_hp = 12 <= visible_hp(frame) <= start_hp - (5 if damaged else 10)
                unlocked = finisher_locked and hiyuki_second_stage(frame) and icon_lit(frame, LIBERATION)
                ready = (lost_hp or unlocked) and not switch_locked(frame, active)
                if ready and recovered:
                    return 'interrupted'
                recovered = ready
            self.sleep(0.08)
            frame = self.guarded_frame()
        return 'unconfirmed'

    def use_button(self, touch, button, active, *, heavy=False, before=None, deadline=None, in_combo=False):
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
                    self.check_frame(frame)
                    raise CombatInputUnconfirmed(f'{active} charge unconfirmed')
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
            dimmed = None
            for attempt in range(10):
                if attempt >= 2:
                    self.sleep(0.025)
                    frame = self.next_frame()
                sample = early if attempt == 0 else frame
                if sample is not None and sample.shape == (720, 1280, 3):
                    if confirmed(sample):
                        break
                    if button == SKILL and before is not None and not icon_lit(sample, SKILL):
                        dimmed = sample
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
        if heavy and active == 'hiyuki':
            # The cyan prompt can outlast the charge. Do not issue another
            # hold for the same prompt, even when the contact ring has faded.
            until = min(deadline, monotonic() + 1.5)
            while monotonic() < until:
                frame = self.guarded_frame()
                if self.ready(frame):
                    if self.team(frame)[0] != active:
                        raise RuntimeError('Unexpected active character after heavy attack')
                    if not hiyuki_heavy_ready(frame) or not enemy_visible(frame, in_combat=True):
                        return
                self.sleep(0.08)
            return False
        if button != ATTACK:
            self.sleep(0.65)

    def finish_transformation(self, touch, state, deadline, practice):
        # Recheck the enemy and the transformation between short holds.
        # Never switch blindly when the form or combat timer expires.
        until = min(deadline, monotonic() + 16)
        while state and lucilla_transformed(state[0]):
            if monotonic() >= until:
                raise CombatStop('Timeout', 'Transformation timed out')
            self.use_button(touch, ATTACK, 'lucilla', heavy=True)
            state = self.action_frame('lucilla', until, practice)
        return state

    def run(self):
        self.report = None
        self.last_frame = None
        self.engaged_at = None
        self.boss_fight = False
        self.last_boss_highlights = None
        self.previous_drops.clear()
        self.info_clear()
        for key in ('Confirmed switches', 'Confirmed combat inputs', 'Confirmed liberations', 'Completed rotations'):
            self.info_set(key, 0)
        practice = self.config.get('Practice one rotation') is True
        outcome, reason = 'Unknown', 'Combat interrupted'
        try:
            outcome, reason = self.fight(MuMuTouch(self.executor), practice)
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
            self.last_boss_highlights = None

        if not practice and outcome in ('Low HP', 'Death') and self.config.get('Recover at beacon') is True:
            self.info_set('Beacon recovery', 'Unconfirmed')
            try:
                self.recover_at_beacon()
                self.info_set('Beacon recovery', 'Confirmed')
            finally:
                self.report = dict(self.info)
                self.last_frame = None
        return self.report

    def fight(self, touch, practice):
        use_liberation = not practice and self.config.get('Use Liberation', True) is True
        active, _ = self.team(self.combat_frame() if practice else self.prepare_touch())
        start = active
        deadline = monotonic() + self.combat_seconds
        state = self.action_frame(active, deadline, practice, entering=True, switching=True)
        if not state:
            return 'No encounter', 'No stable enemy health bar'
        if not practice:
            self.engaged_at = monotonic()
            self.boss_fight = boss_visible(state[0])
            self.previous_drops = self.drops(state[0])
        if active == 'lucilla':
            state = self.finish_transformation(touch, state, deadline, practice)
        rotation_complete = True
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
                if not practice and button == SKILL and switch_locked(frame, active):
                    continue
                if button != ATTACK and (not icon_lit(frame, button) or skill_cooldown(frame, button)):
                    continue
                heavy = not practice and active == 'hiyuki' and button == ATTACK and hiyuki_heavy_ready(frame)
                in_combo = not practice and button == ATTACK and buttons[index - 1] == ATTACK
                confirmed = self.use_button(touch, button, active, heavy=heavy, before=None if practice else frame,
                                            deadline=deadline, in_combo=in_combo)
                if confirmed is False:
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
        return 'Timeout', 'Combat time limit'


class AndroidFarmCombatTask(AndroidAutoCombatTask):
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
