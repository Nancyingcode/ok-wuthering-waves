"""Free Echo farming at Wanji on the Simplified Chinese cloud touch layout."""

from time import monotonic

import cv2
import numpy as np
from ok import Box

from src.combat.AndroidRotation import STRATEGIES
from src.combat.AndroidTeam import add_team_settings
from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidAutoCombatTask import (AndroidFarmCombatTask, CombatInputUnconfirmed, CombatStop, boss_visible,
                                           enemy_visible, visible_hp)
from src.task.AndroidCombatTask import TEAM_Y
from src.task.AndroidDailyTask import AndroidDailyTask


class PickupLayoutUnconfirmed(RuntimeError):
    """Only a failed pre-tap observation allows an independent retreat."""


class AndroidFarmEchoTask(AndroidFarmCombatTask):
    _pickup_touch = None

    # The Wanji death effect can cover the jump control and drop marker
    # beyond the normal five-second target loss window.
    target_loss_seconds = 8
    combat_seconds = 120
    trace_switch_failures = True
    trace_victory_failures = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Farm Echo at Wanji'
        self.description = ('Hiyuki, Lucilla, Suisui (1 → 3 → 2) or Hiyuki, Verina, Suisui (1 → 2 → 3). '
                            'Start in the open world with IPC. Only absorb free Echoes. No Waveplates.')
        self.default_config = {'Repeat Farm Count': 1, 'Use Liberation': True}
        self.config_description = {'Repeat Farm Count': 'Number of boss defeats (1-20). Drops are not guaranteed.'}
        add_team_settings(self)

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

    def combat_drops(self, frame, *, observation=None):
        drops = self.drops(frame, observation=observation)
        if drops or not self.boss_fight:
            return drops, None

        # Background colour can bleed into the two-pixel rim. Require the
        # full grayscale shape AND the colour chest at exactly that location.
        # Keep pickup checks on the original direct and restored matches.
        marker = self.find_one('boss_drop', frame=frame, box=Box(170, 80, 940, 520),
                               use_gray_scale=True, threshold=0.76)
        if not marker:
            return set(), None
        if observation is not None:
            observation.update(gray_score=round(marker.confidence, 6), marker_x=marker.x, marker_y=marker.y)
        chest = self.executor.feature_set.get_feature_by_name(frame, 'boss_drop').mat
        core = chest[2:-2, 2:-2]
        area = Box(marker.x + 2, marker.y + 2, core.shape[1], core.shape[0])
        match = self.find_one('boss_drop', frame=frame, template=core, box=area, threshold=0.78)
        if not match:
            return set(), None
        if observation is not None:
            observation.update(marker='local', core_score=round(match.confidence, 6))
        return {'Boss reward appeared'}, (marker.x, marker.y)

    def can_skip_input(self, frame):
        return boss_visible(frame, in_combat=True)

    def absorb_button(self, frame):
        return self.bright_control(frame, 'absorb', Box(800, 160, 285, 325))

    def new_reward_with_echo(self, frame):
        return ('Boss reward appeared' in self.drops(frame) - self.previous_drops
                and echo_direction(frame) is not None)

    def check_pickup_touch(self):
        touch = self._pickup_touch
        if touch is None:
            return
        touch.check()
        if touch.capture.nemu_impl.nemu_ipc is not touch.ipc:
            raise RuntimeError('MuMu IPC connection changed')
        if touch.active:
            raise CombatStop('Unknown', 'Active contact during pickup or retreat')

    def observe(self):
        # A reconnect during capture invalidates the frame, including inside
        # the shared map and Nexus confirmation sequence.
        frame = super().observe()
        self.check_pickup_touch()
        return frame

    def pickup_reserve(self, frame, y):
        # Glare can affect translucent portrait edges. Require a unique face
        # and support from the same full portrait at that spot.
        # Inset the search box too, so a face cannot drift outside its row.
        portraits = {}
        faces = {}
        for name in STRATEGIES:
            key = 'team_' + name
            portrait = self.find_one(key, frame=frame, box=Box(1125, y - 28, 80, 56), threshold=0.65)
            if portrait:
                portraits[name] = portrait
            template = self.executor.feature_set.get_feature_by_name(frame, key).mat
            face = self.find_one(key, frame=frame, template=template[11:33, 10:31],
                                 box=Box(1135, y - 17, 60, 34), threshold=0.76)
            if face:
                faces[name] = face
        if len(faces) != 1 or faces.keys() != portraits.keys():
            return
        name, = faces
        face, portrait = faces[name], portraits[name]
        if abs(face.x - portrait.x - 10) <= 1 and abs(face.y - portrait.y - 11) <= 1:
            return name

    def check_pickup_reserves(self, frame):
        reserves = {self.pickup_reserve(frame, y) for y in TEAM_Y}
        reserves.discard(None)
        if not reserves.issubset(self.lineup.slots):
            raise RuntimeError('The visible team does not match the selected characters.')
        return len(reserves) == len(TEAM_Y)

    def pickup_team(self, frame):
        if self.team(frame, reject_mismatch=True):
            return True
        # A partial match can only authorize a stable Absorb prompt after
        # victory. Never use it for movement, combat, or a receipt.
        if self._pickup_touch is None or not self.absorb_button(frame):
            return False
        if not self.bright_control(frame, 'world_jump', threshold=0.75) or not self.wanji_marker(frame):
            return False
        if visible_hp(frame) < 45:
            return False
        if any(self.reserve_health(frame, y) != 'normal' for y in TEAM_Y):
            return False
        if not self.check_pickup_reserves(frame):
            return False
        if not self.new_reward_with_echo(frame):
            raise CombatStop('Unknown', 'New pickup reward unconfirmed')
        return True

    def blocked_layout(self, frame):
        # Timed domains can also match the open-world terminal and jump.
        return (self.find_one('domain_clock', frame=frame, threshold=0.7)
                or self.bright_control(frame, 'domain_exit', threshold=0.6)
                or self.bright_control(frame, 'world_pad_menu'))

    def loot_frame(self, *, searching=False):
        # A combat layout retry could silently bridge a covered second prompt.
        frame = self.guarded_frame()
        if frame is None or self.blocked_layout(frame):
            raise CombatStop('Unknown', 'Invalid pickup screen')
        if not self.touch_hud(frame):
            raise PickupLayoutUnconfirmed('Expected the default combat touch layout')
        if not enemy_visible(frame, in_combat=True):
            if self.previous_drops:
                raise CombatStop('Unknown', 'Pre-existing drop during pickup')
            if not self.pickup_team(frame):
                raise PickupLayoutUnconfirmed('Cannot confirm pickup reserves or HP')
            return frame

        # A gold reflection below the shell's red edge can mimic the white stagger gauge.
        # Only search may pause for a fresh frame. Never bridge two absorb prompts across a threat.
        can_recheck = (searching and self.boss_fight and self.ready(frame) and not boss_visible(frame, in_combat=True)
                       and not enemy_visible(frame) and self.new_reward_with_echo(frame))
        if can_recheck and not enemy_visible(without_echo_glare(frame), in_combat=True):
            self.sleep(0.2)
            check = self.guarded_frame()
            if (self.ready(check) and not self.blocked_layout(check)
                    and not enemy_visible(check, in_combat=True) and self.new_reward_with_echo(check)):
                return check
        raise CombatStop('Unknown', 'Enemy returned during pickup')

    def collect(self, touch):
        self.sleep(1.5)
        try:
            button = self.search_echo(touch)
        except PickupLayoutUnconfirmed:
            # Keep click and receipt outside this handler. After a possible
            # tap, even a layout failure must leave the scene untouched.
            if self._pickup_touch is not None:
                try:
                    self.return_to_nexus()
                except Exception as error:
                    self.info_set('Retreat', f'Unconfirmed: {error}')
            raise
        if not button:
            return False
        self.click_box(button, after_sleep=0.25)
        return self.confirm_absorption()

    def search_echo(self, touch):
        previous = None
        stalled = 0
        for _ in range(14):
            started = monotonic()
            frame = self.loot_frame(searching=True)
            button = self.absorb_button(frame)
            if button:
                self.sleep(0.25)
                current = self.absorb_button(self.loot_frame())
                if not current or abs(current.y - button.y) > 5 or abs(current.x - button.x) > 5:
                    previous = None
                    continue
                self.verify_target()
                self.check_pickup_touch()
                if monotonic() - started > 1.5:
                    raise CombatStop('Unknown', 'Absorb prompt expired')
                return current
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
        self.reset_encounter()
        self.info.pop('Retreat', None)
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

    def finish_pickup(self, touch):
        # Only this victory grants pickup and independent retreat. Farm totals
        # can include an earlier defeat and cannot authorize the next trip.
        self._pickup_touch = touch
        try:
            if self.collect(touch):
                self.info_add('Echoes absorbed')
            else:
                self.info_add('No Echo found')
            self.return_to_nexus()
        finally:
            self._pickup_touch = None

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
                # Even a low-HP interruption after the tap must preserve the
                # receipt screen. Keep the whole pickup outside combat retries.
                self.finish_pickup(touch)

    def wanji_marker(self, frame):
        # The player arrow moves onto the centre of the Wanji diamond after
        # approach. Check its outline and an unobscured corner at the same spot.
        icon = self.executor.feature_set.get_feature_by_name(frame, 'wanji_minimap').mat[:, :38]
        marker = self.find_one('wanji_minimap', frame=frame, template=icon,
                               box=Box(70, 34, 116, 116), threshold=0.6)
        if not marker:
            return False
        for x, y, w, h in ((2, 2, 20, 20), (3, 20, 35, 20)):
            area = Box(marker.x + x, marker.y + y, w, h)
            if self.find_one('wanji_minimap', frame=frame, template=icon[y:y + h, x:x + w], box=area, threshold=0.76):
                return True
        return False

    def retreat_ready(self, frame):
        if self._pickup_touch is None:
            return self.ready(frame)
        if frame is None or self.blocked_layout(frame):
            raise CombatStop('Unknown', 'Cannot confirm retreat')
        # Keep the usual route when effects cover the minimap. ready() also
        # rejects a known wrong team before considering independent evidence.
        if self.ready(frame):
            return True
        if not self.touch_hud(frame) or self.page(frame) != 'world' or not self.wanji_marker(frame):
            return False
        self.check_pickup_reserves(frame)
        return True

    def return_to_nexus(self):
        # Never enter the revive flow or tap a reserve from the farm loop.
        for _ in range(12):
            frame = self.observe()
            if self.retreat_ready(frame) and self.bright_control(frame, 'world_jump', threshold=0.75):
                if self._pickup_touch is not None:
                    self.verify_target()
                    self.check_pickup_touch()
                self.travel_to_nexus()
                self.info_set('Retreat', 'Returned to Resonance Nexus')
                return
            self.sleep(0.25)
        raise CombatStop('Unknown', 'Cannot confirm retreat')

    def run(self, *, count=None, team=None):
        self.report = None
        self.info_clear()
        with self.use_team(team):
            return self._run_farm(count)

    def _run_farm(self, count):
        for key in ('Boss defeats', 'Echoes absorbed', 'No Echo found', 'Failed attempts'):
            self.info_set(key, 0)
        outcome, reason = 'Unknown', 'Combat interrupted'
        try:
            if count is None:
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
        return self.report


def scene_unchanged(before, after):
    # Avoid the character's idle animation and the animated touch controls.
    floor = np.s_[380:545:4, 290:500:4]
    return cv2.absdiff(before[floor], after[floor]).mean() < 4


def echo_gold(region):
    b, g, r = cv2.split(region.astype(np.int16))
    return (r > 220) & (b > 95) & (g - b > 16) & (g - b < 80) & (r - g > 8) & (r - g < 55)


def without_echo_glare(frame):
    # Only suppress bright gold capable of counting as a gauge, leaving genuine white bars intact.
    filtered = frame.copy()
    scene = filtered[:477]
    scene[echo_gold(scene) & (scene[:, :, 0] > 145)] = 0
    return filtered


def echo_direction(frame):
    # Golden facets on the dropped shell form broad clusters on either
    # side of the dark core. Keep the HUD and player health out of the mask.
    _, xs = np.nonzero(echo_gold(frame[95:385, 190:1260]))
    if len(xs) >= 800:
        return int(np.median(xs)) + 190
