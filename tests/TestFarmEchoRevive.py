import unittest
from unittest.mock import Mock

from ok.task.exceptions import TaskDisabledException
from src.task.BaseCombatTask import CharDeadException, CharRevivedException
from tests.TestFarmEchoPickup import make_task


class TestFarmEchoRevive(unittest.TestCase):
    def test_world_revive_resumes_at_boss_and_counts_only_completed_rounds(self):
        for teleport_enabled in (False, True):
            for deaths, attempts, pickups in ((1, 3, 2), (3, 3, 0)):
                with self.subTest(teleport_enabled=teleport_enabled, deaths=deaths):
                    task = make_task({'Repeat Farm Count': 2})
                    task.teleport_to_boss_enabled.return_value = teleport_enabled
                    task.pick_echo.return_value = True

                    def combat_once(**kwargs):
                        if task.combat_once.call_count <= deaths:
                            task.is_revived = True
                            raise CharRevivedException
                        return True

                    task.combat_once.side_effect = combat_once
                    task.do_run()

                    self.assertEqual(attempts, task.combat_once.call_count)
                    self.assertEqual(pickups, task.pick_echo.call_count)
                    self.assertEqual(pickups, task.incr_drop.call_count)
                    self.assertEqual(int(teleport_enabled), task.teleport_to_configured_boss_and_prepare.call_count)
                    self.assertEqual(max(1, pickups), task.manage_boss_interactions.call_count)

    def test_missing_combat_after_revive_does_not_consume_a_round(self):
        task = make_task({'Repeat Farm Count': 1})

        def combat_once(**kwargs):
            task.pick_echo.assert_not_called()
            if task.combat_once.call_count == 1:
                task.is_revived = True
                raise CharRevivedException
            return task.combat_once.call_count == 3

        task.combat_once.side_effect = combat_once
        task.pick_echo.return_value = True
        task.do_run()

        self.assertEqual(3, task.combat_once.call_count)
        task.pick_echo.assert_called_once()
        task.incr_drop.assert_called_once_with(True)

    def test_world_recovery_closes_popup_before_healing_and_preserves_cancellation(self):
        task = make_task()
        actions = Mock()
        task.close_revive_popup = actions.close
        task.teleport_to_heal = actions.heal
        task.run_until = Mock()
        task.teleport_to_nearest_boss = actions.return_to_boss
        task.execute_treasure_hunt = Mock()
        actions.heal.side_effect = [RuntimeError('no waypoint'), TaskDisabledException(), None]
        self.assertFalse(task.revive_action())
        self.assertFalse(task.is_revived)
        with self.assertRaises(TaskDisabledException):
            task.revive_action()
        actions.return_to_boss.assert_not_called()
        self.assertTrue(task.revive_action())
        self.assertTrue(task.is_revived)
        self.assertEqual(['close', 'heal'] * 3 + ['return_to_boss'],
                         [call[0] for call in actions.mock_calls])

    def test_failed_recovery_after_walking_to_boss_stops(self):
        task = make_task({'Repeat Farm Count': 1})
        task.teleport_to_boss_enabled.return_value = True
        task._teleport_walk_result = 'combat'
        task.combat_once.side_effect = CharDeadException
        with self.assertRaises(CharDeadException):
            task.do_run()
        task.teleport_to_configured_boss_and_prepare.assert_called_once()
        task.pick_echo.assert_not_called()
