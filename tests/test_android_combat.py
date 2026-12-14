import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from ok.feature.FeatureSet import FeatureSet

from scripts.mumu_daily import daily_config
from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidCombatTask import AndroidCombatTask, portraits, return_slot, skill_cooldown
from tests.test_android_daily import screenshot


class TestAndroidCombat(unittest.TestCase):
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
        self.task = AndroidCombatTask(self.executor, None)
        self.task.next_frame = Mock()
        self.task.sleep = Mock()
        self.world = screenshot('combat_touch.png')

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
