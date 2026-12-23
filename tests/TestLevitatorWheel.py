import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from ok import TaskDisabledException
from src.combat.CombatCheck import CombatCheck


class ChildSessionInteraction:
    def __init__(self):
        self.capture = Mock()


class TestLevitatorWheel(unittest.TestCase):
    def setUp(self):
        self.cursor = self.enterContext(patch('src.combat.CombatCheck.win32api'))
        self.cursor.GetCursorPos.return_value = (42, 39)
        self.clock = self.enterContext(patch('src.combat.CombatCheck.time')).time
        self.clock.return_value = 0
        self.task = Mock(config={}, key_config={'Wheel Key': 'tab'})
        self.task.find_one.return_value = None
        self.task.has_char.return_value = False
        self.task.is_open_world_auto_combat.return_value = False
        self.task.in_team.side_effect = [(True,), (False,), (False,)]
        self.task.wait_feature.side_effect = [SimpleNamespace(x=10, y=20), True]
        self.task.executor.interaction.capture.get_abs_cords.return_value = (110, 220)
        self.task.target_enemy.return_value = True

    def assert_no_host_cursor(self):
        self.assertEqual(self.cursor.mock_calls, [])
        self.task.executor.interaction.capture.get_abs_cords.assert_not_called()

    def test_desktop_restores_cursor_after_wheel_selection_settles(self):
        events = Mock()
        events.attach_mock(self.cursor, 'cursor')
        events.attach_mock(self.task.move, 'move')
        events.attach_mock(self.task.send_key_up, 'release')
        events.attach_mock(self.task.sleep, 'sleep')
        events.attach_mock(self.task.target_enemy, 'retarget')
        self.assertTrue(CombatCheck.ensure_levitator(self.task))
        self.task.send_key_down.assert_called_once_with('tab')
        self.task.executor.interaction.capture.get_abs_cords.assert_called_once_with(10, 20)
        self.assertEqual(events.mock_calls, [
            call.sleep(0.2), call.sleep(0.4), call.sleep(0.1),
            call.cursor.GetCursorPos(), call.move(10, 20), call.cursor.SetCursorPos((110, 220)),
            call.sleep(0.1), call.release('tab'), call.sleep(0.2),
            call.cursor.SetCursorPos((42, 39)), call.retarget(),
        ])

    def test_child_interaction_only_moves_session_cursor(self):
        self.task.executor.interaction = ChildSessionInteraction()
        self.assertTrue(CombatCheck.ensure_levitator(self.task))
        self.task.move.assert_called_once_with(10, 20)
        self.task.send_key_up.assert_called_once_with('tab')
        self.assert_no_host_cursor()

    def test_child_window_cancellation_releases_without_host_access(self):
        self.task.hwnd.is_child_session = True
        self.task.move.side_effect = TaskDisabledException()
        with self.assertRaises(TaskDisabledException):
            CombatCheck.ensure_levitator(self.task)
        self.task.send_key_up.assert_called_once_with('tab')
        self.assert_no_host_cursor()
        self.task.target_enemy.assert_not_called()

    def test_cancel_while_opening_releases_wheel(self):
        self.task.sleep.side_effect = [None, TaskDisabledException()]
        with self.assertRaises(TaskDisabledException):
            CombatCheck.ensure_levitator(self.task)
        self.task.send_key_up.assert_called_once_with('tab')
        self.assert_no_host_cursor()

    def test_wheel_open_timeout_releases_key(self):
        self.clock.side_effect = [0, 0, 1]
        self.task.in_team.side_effect = [(True,), (True,)]
        self.assertFalse(CombatCheck.ensure_levitator(self.task))
        self.task.send_key_up.assert_called_once_with('tab')
        self.task.wait_feature.assert_not_called()
        self.assert_no_host_cursor()

    def test_missing_tool_releases_without_moving(self):
        self.task.wait_feature.side_effect = [None]
        with self.assertRaisesRegex(Exception, 'no levitator tool'):
            CombatCheck.ensure_levitator(self.task)
        self.task.send_key_up.assert_called_once_with('tab')
        self.task.move.assert_not_called()
        self.assert_no_host_cursor()

    def test_desktop_move_failure_releases_and_restores(self):
        self.task.move.side_effect = RuntimeError('failed to move')
        with self.assertRaisesRegex(RuntimeError, 'failed to move'):
            CombatCheck.ensure_levitator(self.task)
        self.task.send_key_up.assert_called_once_with('tab')
        self.cursor.SetCursorPos.assert_called_once_with((42, 39))
        self.task.target_enemy.assert_not_called()

    def test_desktop_release_failure_still_restores_cursor(self):
        self.task.send_key_up.side_effect = TaskDisabledException()
        with self.assertRaises(TaskDisabledException):
            CombatCheck.ensure_levitator(self.task)
        self.task.send_key_up.assert_called_once_with('tab')
        self.assertEqual(self.cursor.SetCursorPos.call_args_list, [call((110, 220)), call((42, 39))])
        self.task.target_enemy.assert_not_called()

    def test_cancel_after_release_restores_without_releasing_twice(self):
        self.task.sleep.side_effect = [None, None, None, None, TaskDisabledException()]
        with self.assertRaises(TaskDisabledException):
            CombatCheck.ensure_levitator(self.task)
        self.task.send_key_up.assert_called_once_with('tab')
        self.assertEqual(self.cursor.SetCursorPos.call_args_list, [call((110, 220)), call((42, 39))])
        self.task.target_enemy.assert_not_called()


if __name__ == '__main__':
    unittest.main()
