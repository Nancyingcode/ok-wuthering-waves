import unittest
from itertools import count
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import cv2
from ok.feature.FeatureSet import FeatureSet

from src.mumu import daily_config
from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidAutoCombatTask import (ATTACK, ECHO, LIBERATION, AndroidAutoCombatTask, boss_visible,
                                           enemy_visible, hiyuki_heavy_ready, hiyuki_second_stage, liberation_ready,
                                           lucilla_transformed, touch_pulse)
from src.task.AndroidCombatTask import SKILL, AndroidCombatTask, portraits, return_slot, skill_cooldown
from tests.test_android_daily import ROOT, screenshot


class AndroidCombatCase(unittest.TestCase):
    task_class = AndroidCombatTask

    @classmethod
    def setUpClass(cls):
        cls.features = FeatureSet(False, None, 0.002, 0.002, **daily_config()['template_matching'])

    def setUp(self):
        self.down = Mock(return_value=0)
        self.up = Mock(return_value=0)
        lib = SimpleNamespace(nemu_input_event_finger_touch_down=self.down, nemu_input_event_finger_touch_up=self.up)
        self.ipc = SimpleNamespace(lib=lib, connect_id=42, display_id=0, instance_id=3)
        self.capture = SimpleNamespace(nemu_impl=SimpleNamespace(nemu_ipc=self.ipc), get_frame=Mock())
        self.manager = SimpleNamespace(capture_method=self.capture, index=3, verify_target=Mock())
        self.executor = SimpleNamespace(device_manager=self.manager, current_task=None, exit_event=Event(),
                                        check_enabled=Mock(), blocked_by_pause=Mock(return_value=False),
                                        config={'client': 'cloud'}, feature_set=self.features, scene=None, debug=False)
        self.task = self.task_class(self.executor, None)
        self.task.next_frame = Mock()
        self.task.sleep = Mock()
        self.world = screenshot('combat_touch.png')


class TestAndroidCombat(AndroidCombatCase):
    def test_nested_release_on_stop(self):
        touch = MuMuTouch(self.executor)
        with self.assertRaisesRegex(RuntimeError, 'interrupted'):
            with touch.finger(1, 202, 544) as drag:
                drag(202, 474)
                with touch.finger(2, 1133, 508):
                    self.executor.exit_event.set()
                    touch.hold(1)
        self.assertEqual(self.down.call_args_list, [call(42, 0, 1, 202, 544), call(42, 0, 1, 202, 474),
                                                   call(42, 0, 2, 1133, 508)])
        self.assertEqual(self.up.call_args_list, [call(42, 0, 2), call(42, 0, 1)])
        self.assertFalse(touch.active)

    def test_pause_and_failed_second_finger_release_first(self):
        touch = MuMuTouch(self.executor)
        with self.assertRaisesRegex(RuntimeError, 'interrupted'):
            with touch.finger(1, 202, 544):
                self.executor.current_task = SimpleNamespace(paused=True)
                touch.hold(1)
        self.up.assert_called_once_with(42, 0, 1)
        self.executor.current_task = None
        self.up.reset_mock()
        self.down.side_effect = [0, 1]
        with self.assertRaisesRegex(RuntimeError, 'down failed'):
            with touch.finger(1, 202, 544), touch.finger(2, 1133, 508):
                self.fail('Second finger should have failed')
        self.assertEqual(self.up.call_args_list, [call(42, 0, 2), call(42, 0, 1)])

    def test_missing_ipc_or_wrong_instance_never_touches(self):
        self.task.next_frame.return_value = self.world
        self.manager.index = 1
        with self.assertRaisesRegex(RuntimeError, 'IPC'):
            self.task.run()
        self.manager.capture_method = SimpleNamespace()
        with self.assertRaisesRegex(RuntimeError, 'IPC'):
            self.task.run()
        self.down.assert_not_called()
        self.up.assert_not_called()

    def test_invalid_contact_or_changed_connection(self):
        touch = MuMuTouch(self.executor)
        with self.assertRaises(ValueError), touch.finger(1, 1280, 540):
            self.fail('Out of bounds')
        self.down.assert_not_called()
        self.up.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, 'connection changed'):
            with touch.finger(1, 202, 544) as drag:
                self.ipc.connect_id = 43
                drag(202, 474)
        self.down.assert_called_once()
        self.up.assert_not_called()

    def test_blocked_layout_and_cooldown_prevent_input(self):
        missing = self.world.copy()
        missing[245:320, 1130:1220] = 0
        for frame in [missing, self.world // 2, screenshot('world_pad.png'), screenshot('combat_cooldown.png')]:
            self.task.next_frame.return_value = frame
            self.task.report = {'stale': True}
            with self.assertRaises(RuntimeError):
                self.task.run()
            self.assertIsNone(self.task.report)
        self.down.assert_not_called()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_complete_sequence_on_ipc_frames(self, hold):
        switched = screenshot('combat_switched.png')
        cooling = screenshot('combat_cooldown.png')
        skill = screenshot('combat_skill.png')
        self.assertTrue(skill_cooldown(skill))
        self.assertTrue(skill_cooldown(cooling))
        self.task.next_frame.side_effect = [self.world, self.world, cooling, switched, self.world]
        moving = screenshot('combat_moving.png')
        self.capture.get_frame.side_effect = [self.world, moving, moving, screenshot('combat_jump.png'),
                                              None, self.world, skill]
        self.executor.frame = cooling
        self.executor.wait_condition = lambda check, *args, **kwargs: check()
        report = self.task.run()
        self.assertEqual(list(report.values()), ['Yes'] * 4)
        self.assertEqual([args.args[2] for args in self.up.call_args_list], [2, 1, 1, 1, 1])
        self.assertEqual(self.down.call_count, 10)
        self.manager.verify_target.assert_called_with('com.kuro.cloudgame')

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_no_simultaneous_feedback_stops_before_skill(self, hold):
        moving = screenshot('combat_moving.png')
        self.task.next_frame.return_value = self.world
        self.capture.get_frame.return_value = moving
        with self.assertRaisesRegex(RuntimeError, 'Simultaneous'):
            self.task.run()
        self.assertEqual(self.up.call_args_list, [call(42, 0, 2), call(42, 0, 1)])

    def test_reordered_team_and_ambiguous_switch(self):
        before = portraits(self.world)
        after = portraits(screenshot('combat_switched.png'))
        self.assertEqual(return_slot(before, after), 0)
        self.assertEqual(return_slot(before, after[::-1]), 1)
        self.assertIsNone(return_slot(before, before))
        self.assertIsNone(return_slot(before, [after[0], after[0]]))
        self.assertIsNone(return_slot(before, [before[1], before[1]]))


class TestAndroidAutoCombat(AndroidCombatCase):
    task_class = AndroidAutoCombatTask

    def setUp(self):
        super().setUp()
        self.task.config = {}
        self.lucilla = screenshot('combat_switched.png')
        # Simulate the outgoing character replacing the lower reserve.
        self.suisui = self.world.copy()
        self.suisui[248:310, 1140:1210] = self.lucilla[156:218, 1140:1210]
        self.feedback = self.world.copy()
        self.feedback[400:690, 765:1250] = screenshot('combat_buttons.png')
        self.capture.get_frame.return_value = self.feedback
        clock = patch('src.task.AndroidAutoCombatTask.monotonic', side_effect=count(step=0.1))
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    @staticmethod
    def with_enemy(frame, name='cloud_game_combat'):
        source = cv2.imread(str(ROOT / 'tests/images' / (name + '.png')))
        height = round(1280 * source.shape[0] / source.shape[1])
        scene = cv2.resize(source, (1280, height), interpolation=cv2.INTER_AREA)
        # Replay the existing combat footage region with the Android HUD.
        result = frame.copy()
        bottom = min(475, height)
        result[32:bottom, 390:895] = scene[32:bottom, 390:895]
        return result

    def test_enemy_regions_and_idle_screens(self):
        for name in ('cloud_game_combat', 'in_combat', 'fleurdelys_health_bar'):
            self.assertTrue(enemy_visible(self.with_enemy(self.world, name)), name)
        for frame in (self.world, self.lucilla, self.feedback, self.with_enemy(self.world, 'in_combat3')):
            self.assertFalse(enemy_visible(frame))

    def replay(self, name, x, y, base=None):
        # Keep only anonymous HUD regions from the live 1280x720 captures.
        frame = (self.world if base is None else base).copy()
        crop = screenshot(f'combat_{name}.png')
        h, w = crop.shape[:2]
        frame[y:y + h, x:x + w] = crop
        return frame

    def test_android_bars_and_red_scenery(self):
        boss = self.replay('boss', 442, 35)
        self.assertTrue(boss_visible(boss))
        self.assertTrue(enemy_visible(boss))
        staggered = self.replay('staggered', 442, 35)
        self.assertTrue(boss_visible(staggered))
        staggered[39:45, 455:830] = 0
        self.assertFalse(boss_visible(staggered))
        boss[35:49, 442:846] = 0
        self.assertFalse(enemy_visible(boss))
        for frame in (self.replay('hit', 798, 81), self.replay('striped', 345, 118)):
            self.assertTrue(enemy_visible(frame))
            self.assertFalse(boss_visible(frame))
        foliage = self.replay('foliage', 689, 0)
        self.assertFalse(enemy_visible(foliage))
        self.task.next_frame.return_value = foliage
        self.assertEqual(self.task.run()['Confirmed switches'], 0)
        self.down.assert_not_called()

    def test_nearly_empty_boss_bar_requires_fill_and_both_edges(self):
        for name in ('boss_sliver', 'boss_sliver_staggered'):
            with self.subTest(name=name):
                frame = self.replay(name, 442, 35)
                self.assertTrue(boss_visible(frame))
                self.assertTrue(enemy_visible(frame))
                empty = frame.copy()
                empty[38:44, 452:479] = 0
                self.assertFalse(boss_visible(empty))
                for y in (37, 44):
                    missing_edge = frame.copy()
                    missing_edge[y, 480:830] = 0
                    self.assertFalse(boss_visible(missing_edge))

    def test_boss_sliver_keeps_combat_until_the_bar_disappears(self):
        low = self.replay('boss_sliver', 442, 35)
        self.task.next_frame.side_effect = [self.world, low, low] + [self.world] * 50
        state = self.task.action_frame('hiyuki', 90, False)
        self.assertIsNotNone(state)
        self.assertEqual(self.task.next_frame.call_count, 3)
        self.assertIsNone(self.task.action_frame('hiyuki', 90, False))

    def test_depleted_gauge_only_sustains_combat_with_boss_status(self):
        depleted = self.replay('boss_depleted', 385, 21)
        self.task.next_frame.return_value = depleted
        self.assertIsNone(self.task.action_frame('hiyuki', 90, False, entering=True))
        self.assertIsNotNone(self.task.action_frame('hiyuki', 90, False))
        for region in ((slice(21, 62), slice(385, 430)), (slice(35, 49), slice(442, 846))):
            incomplete = depleted.copy()
            incomplete[region] = 0
            self.task.next_frame.return_value = incomplete
            self.assertIsNone(self.task.action_frame('hiyuki', 90, False))

    def test_shifted_intro_portraits_and_defeated_reserve(self):
        self.assertEqual(self.task.team(self.replay('intro', 1110, 145)),
                         ('lucilla', {'suisui': 0, 'hiyuki': 1}))
        self.assertEqual(self.task.team(self.replay('low_hp', 1110, 145)),
                         ('suisui', {'lucilla': 0, 'hiyuki': 1}))
        down = self.replay('defeated', 1110, 145)
        self.assertIsNone(self.task.team(down))
        self.task.next_frame.return_value = down
        with self.assertRaisesRegex(RuntimeError, 'layout'):
            self.task.run()
        self.down.assert_not_called()

    def test_combat_button_states(self):
        self.assertTrue(skill_cooldown(self.replay('timer', 874, 599)))
        self.assertTrue(touch_pulse(self.replay('pulse', 935, 476), ATTACK))
        self.assertFalse(touch_pulse(self.world, ATTACK))
        self.assertTrue(liberation_ready(self.replay('liberation', 780, 525)))
        self.assertFalse(liberation_ready(self.world))
        flash = self.world.copy()
        flash[525:622, 780:878] = 255
        self.assertFalse(liberation_ready(flash))

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_first_cast_unlocks_a_lit_finisher(self, hold):
        finisher = self.replay('finisher', 780, 525)
        self.assertTrue(liberation_ready(finisher))
        self.assertTrue(hiyuki_second_stage(finisher))
        self.assertFalse(hiyuki_second_stage(self.replay('liberation', 780, 525)))
        self.assertTrue(hiyuki_heavy_ready(self.replay('heavy', 941, 489)))
        self.assertFalse(hiyuki_heavy_ready(self.world))
        self.task.next_frame.side_effect = [None, finisher, finisher, None, self.world, self.world]
        touch = MuMuTouch(self.executor)
        self.task.cast_liberation(touch, 'hiyuki', 90)
        self.task.cast_liberation(touch, 'hiyuki', 90, finisher=True)
        self.assertEqual(hold.call_args_list, [call(0.12), call(0.75)])
        self.assertEqual(self.task.info['Confirmed liberations'], 2)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_liberation_waits_for_hud_and_energy_change(self, hold):
        ready = self.replay('liberation', 780, 525, self.suisui)
        self.task.next_frame.side_effect = [ready, None, self.suisui, None, self.suisui, self.suisui]
        self.task.cast_liberation(MuMuTouch(self.executor), 'suisui', 90)
        self.assertEqual(self.task.next_frame.call_count, 6)
        self.assertEqual(self.task.info['Confirmed liberations'], 1)
        self.down.assert_called_once_with(42, 0, 1, *LIBERATION)
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_liberation_never_retries_or_accepts_another_character(self, hold):
        self.task.next_frame.return_value = self.replay('liberation', 780, 525, self.suisui)
        with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
            self.task.cast_liberation(MuMuTouch(self.executor), 'suisui', 90)
        self.down.assert_called_once()
        self.task.next_frame.return_value = self.world
        with self.assertRaisesRegex(RuntimeError, 'Unexpected active'):
            self.task.cast_liberation(MuMuTouch(self.executor), 'suisui', 90)
        self.assertEqual(self.down.call_count, self.up.call_count)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_lucilla_checks_blade_between_heavy_attacks(self, hold):
        pistol = self.replay('boss', 442, 35, self.lucilla)
        blade = self.replay('transformed', 985, 525, pistol)
        self.assertFalse(lucilla_transformed(pistol))
        self.assertTrue(lucilla_transformed(blade))
        self.task.next_frame.side_effect = [blade, pistol]
        result = self.task.finish_transformation(MuMuTouch(self.executor), (blade, {}), 90, False)
        self.assertIs(result[0], pistol)
        self.assertEqual(self.down.call_args_list, [call(42, 0, 1, *ATTACK)] * 2)
        self.assertEqual(self.up.call_count, 2)
        self.assertIn(call(0.48), hold.call_args_list)

    def test_portraits_follow_slots_and_reject_duplicates(self):
        self.assertEqual(self.task.team(self.world), ('hiyuki', {'lucilla': 0, 'suisui': 1}))
        self.assertEqual(self.task.team(self.suisui), ('suisui', {'lucilla': 0, 'hiyuki': 1}))
        self.assertEqual(self.task.team(self.lucilla), ('lucilla', {'hiyuki': 0, 'suisui': 1}))
        duplicate = self.world.copy()
        duplicate[248:310, 1140:1210] = duplicate[156:218, 1140:1210]
        self.assertIsNone(self.task.team(duplicate))
        self.assertFalse(self.task.ready(duplicate))

    def test_no_input_for_idle_or_single_enemy_frame(self):
        self.task.next_frame.side_effect = [self.world, self.with_enemy(self.world)] + [self.world] * 100
        self.assertEqual(self.task.run()['Confirmed switches'], 0)
        self.down.assert_not_called()

    def test_blocked_or_wrong_team_clears_state(self):
        self.task.config = {'Practice one rotation': True}
        missing = self.world.copy()
        missing[245:315, 1140:1210] = 0
        for frame in (self.world // 2, screenshot('world_pad.png'), missing):
            self.task.next_frame.return_value = frame
            self.task.report = {'stale': True}
            with self.assertRaises(RuntimeError):
                self.task.run()
            self.assertIsNone(self.task.report)
        self.down.assert_not_called()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_unconfirmed_switch_prevents_attacks(self, hold):
        self.task.config = {'Practice one rotation': True}
        self.task.next_frame.return_value = self.world
        with self.assertRaisesRegex(RuntimeError, 'switch unconfirmed'):
            self.task.run()
        self.down.assert_called_once_with(42, 0, 1, 1173, 278)
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_switch_retry_requires_stable_enemy_and_same_team(self, hold):
        enemy = self.replay('boss', 442, 35)
        self.task.next_frame.side_effect = [enemy] * 6 + [self.suisui]
        self.task.change_character(MuMuTouch(self.executor), 1, 'hiyuki', 'suisui', 90, False)
        self.assertEqual(self.down.call_count, 2)
        self.assertEqual(self.task.info['Confirmed switches'], 1)
        self.down.reset_mock()
        self.task.next_frame.side_effect = [enemy] * 5 + [self.world]
        with self.assertRaisesRegex(RuntimeError, 'switch unconfirmed'):
            self.task.change_character(MuMuTouch(self.executor), 1, 'hiyuki', 'suisui', 90, False)
        self.down.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_waits_out_hit_before_switch_and_retry(self, hold):
        enemy = self.replay('boss', 442, 35)
        locked = self.replay('switch_locked', 780, 525, enemy)
        recovered = self.replay('switch_recovered', 780, 525, enemy)
        self.task.next_frame.side_effect = [locked, recovered, locked, recovered, recovered]
        state = self.task.action_frame('hiyuki', 90, False, switching=True)
        self.assertIs(state[0], recovered)
        self.assertEqual(self.task.next_frame.call_count, 5)
        self.task.next_frame.reset_mock()
        self.task.next_frame.side_effect = [recovered] * 5 + [locked] * 3 + [recovered] * 3 + [self.suisui]
        taps = []

        def tap(*args):
            taps.append(self.task.next_frame.call_count)
            return 0

        self.down.side_effect = tap
        self.task.change_character(MuMuTouch(self.executor), 1, 'hiyuki', 'suisui', 90, False)
        self.assertEqual(taps, [0, 11])

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_still_locked_never_retries(self, hold):
        self.task.next_frame.return_value = self.replay('switch_locked', 780, 525, self.replay('boss', 442, 35))
        with self.assertRaisesRegex(RuntimeError, 'switch unconfirmed'):
            self.task.change_character(MuMuTouch(self.executor), 1, 'hiyuki', 'suisui', 90, False)
        self.down.assert_called_once()
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_late_switch_while_locked_never_replays(self, hold):
        locked = self.replay('switch_locked', 780, 525, self.replay('boss', 442, 35))
        self.task.next_frame.side_effect = [locked] * 6 + [self.suisui]
        self.task.change_character(MuMuTouch(self.executor), 1, 'hiyuki', 'suisui', 90, False)
        self.down.assert_called_once()
        self.assertEqual(self.task.info['Confirmed switches'], 1)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_suisui_delayed_skill_timer_confirms_only_one_tap(self, hold):
        before = self.replay('boss', 442, 35, self.suisui)
        cooling = self.replay('suisui_timer', 874, 599, before)
        self.capture.get_frame.return_value = before
        self.task.next_frame.side_effect = [before] * 9 + [cooling]
        self.task.use_button(MuMuTouch(self.executor), SKILL, 'suisui', before=before, deadline=90)
        self.down.assert_called_once_with(42, 0, 1, *SKILL)
        self.up.assert_called_once()
        self.assertEqual(self.task.info['Confirmed combat inputs'], 1)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hit_interrupts_hiyuki_skill_without_replaying_or_counting(self, hold):
        enemy = self.replay('boss', 442, 35)
        before, hit, recovered = [self.replay('hiyuki_' + name, 533, 570, enemy)
                                  for name in ('before', 'hit', 'recovered')]
        self.capture.get_frame.return_value = before
        self.task.next_frame.side_effect = [before] * 7 + [hit, hit, recovered, recovered]
        self.task.use_button(MuMuTouch(self.executor), SKILL, 'hiyuki', before=before, deadline=90)
        self.down.assert_called_once_with(42, 0, 1, *SKILL)
        self.up.assert_called_once()
        self.assertEqual(self.task.info.get('Confirmed combat inputs', 0), 0)
        self.assertEqual(self.task.next_frame.call_count, 11)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_unconfirmed_skill_requires_damage_and_recovery(self, hold):
        enemy = self.replay('boss', 442, 35)
        before, hit, recovered = [self.replay('hiyuki_' + name, 533, 570, enemy)
                                  for name in ('before', 'hit', 'recovered')]
        self.capture.get_frame.return_value = before
        wrong_team = self.replay('hiyuki_recovered', 533, 570, self.replay('boss', 442, 35, self.suisui))
        lost_enemy = self.replay('hiyuki_recovered', 533, 570)
        for last, after in ((hit, before), (hit, hit), (before, recovered), (hit, lost_enemy), (hit, wrong_team)):
            self.down.reset_mock()
            self.clock.side_effect = count(step=0.1)
            self.task.next_frame.side_effect = [last] * 8 + [after] * 40
            with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
                self.task.use_button(MuMuTouch(self.executor), SKILL, 'hiyuki', before=before, deadline=90)
            self.down.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_delay_cannot_extend_combat_deadline(self, hold):
        before = self.replay('hiyuki_before', 533, 570, self.replay('boss', 442, 35))
        hit = self.replay('hiyuki_hit', 533, 570, before)
        recovered = self.replay('hiyuki_recovered', 533, 570, before)
        self.capture.get_frame.return_value = before
        self.task.next_frame.side_effect = [hit] * 8 + [recovered, recovered]
        with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
            self.task.use_button(MuMuTouch(self.executor), SKILL, 'hiyuki', before=before, deadline=0.15)
        self.down.assert_called_once()
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_liberation_setting_and_practice(self, hold):
        ready = self.replay('liberation', 780, 525, self.suisui)
        for practice, enabled in ((False, True), (False, False), (True, True)):
            self.task.config = {'Practice one rotation': practice, 'Use Liberation': enabled}
            frames = iter([self.world, ready, self.lucilla, self.world])
            self.task.next_frame.side_effect = None
            self.task.next_frame.return_value = self.replay('boss', 442, 35, next(frames))
            self.down.reset_mock()
            self.clock.side_effect = count(step=0.1)

            def tap(handle, display, finger, x, y):
                if x == 1173:
                    self.task.next_frame.return_value = self.replay('boss', 442, 35, next(frames))
                elif (x, y) == LIBERATION:
                    self.task.next_frame.return_value = self.replay('boss', 442, 35, self.suisui)
                elif x == ATTACK[0] and not practice:
                    self.clock.side_effect = count(start=91)
                return 0

            self.down.side_effect = tap
            report = self.task.run()
            expected = int(enabled and not practice)
            self.assertEqual(report['Confirmed liberations'], expected)
            self.assertEqual(self.down.call_args_list.count(call(42, 0, 1, *LIBERATION)), expected)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_practice_restores_team_and_skips_cooldowns(self, hold):
        self.task.config = {'Practice one rotation': True}
        frames = iter([self.world, self.suisui, self.lucilla, self.feedback])
        self.task.next_frame.return_value = next(frames)

        def tap(handle, display, finger, x, y):
            if x == 1173:
                self.task.next_frame.return_value = next(frames)
            return 0

        self.down.side_effect = tap
        result = self.task.run()
        self.assertEqual(result['Completed rotations'], 1)
        self.assertEqual(result['Confirmed switches'], 3)
        self.assertEqual(result['Confirmed combat inputs'], 14)
        self.assertEqual(self.up.call_count, self.down.call_count)
        self.assertIn(call(1.25), hold.call_args_list)
        self.assertTrue(skill_cooldown(self.feedback, ECHO))
        self.assertTrue(skill_cooldown(self.feedback, SKILL))

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_auto_reacquires_then_stops_on_target_loss(self, hold):
        start = self.with_enemy(self.world)
        engaged = self.with_enemy(self.suisui)
        self.task.next_frame.side_effect = [
            start, start, start, self.suisui, self.suisui, engaged, engaged, *([self.suisui] * 20),
        ]
        result = self.task.run()
        self.assertEqual(result['Completed rotations'], 0)
        self.assertEqual(self.down.call_args_list, [call(42, 0, 1, 1173, 278), call(42, 0, 1, *SKILL)])

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_auto_rotates_again_and_obeys_deadline(self, hold):
        frames = [self.with_enemy(frame) for frame in (self.world, self.suisui, self.lucilla)]
        switches = []
        self.task.next_frame.side_effect = lambda: frames[len(switches) % 3]

        def tap(handle, display, finger, x, y):
            if x == 1173:
                switches.append(y)
                if len(switches) == 6:
                    self.clock.side_effect = count(start=91)
            return 0

        self.down.side_effect = tap
        result = self.task.run()
        self.assertEqual(switches, [278, 186, 186] * 2)
        self.assertEqual(result['Completed rotations'], 1)
        self.assertEqual(result['Confirmed combat inputs'], 24)
        self.assertEqual(self.up.call_count, self.down.call_count)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_missed_feedback_stops_without_repress(self, hold):
        self.capture.get_frame.return_value = self.world
        self.task.next_frame.return_value = self.world
        with self.assertRaisesRegex(RuntimeError, 'touch unconfirmed'):
            self.task.use_button(MuMuTouch(self.executor), ATTACK, 'hiyuki')
        self.down.assert_called_once()
        self.up.assert_called_once()

    def test_occluded_team_requires_fresh_foreground_check(self):
        blocked = self.world.copy()
        blocked[248:310, 1140:1210] = 0
        self.task.next_frame.side_effect = [blocked, self.world]
        self.assertIs(self.task.combat_frame(), self.world)
        self.assertEqual(self.manager.verify_target.call_count, 2)
        self.down.assert_not_called()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_attack_feedback_after_release_never_replays(self, hold):
        self.capture.get_frame.return_value = self.world
        self.task.next_frame.side_effect = [self.world, self.feedback]
        self.task.use_button(MuMuTouch(self.executor), ATTACK, 'hiyuki')
        self.down.assert_called_once_with(42, 0, 1, *ATTACK)
        self.up.assert_called_once()
