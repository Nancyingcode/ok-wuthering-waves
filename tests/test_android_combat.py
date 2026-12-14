import unittest
from itertools import count
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import cv2
from ok.feature.FeatureSet import FeatureSet

from scripts.mumu_daily import daily_config
from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidAutoCombatTask import ATTACK, ECHO, AndroidAutoCombatTask, enemy_visible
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
