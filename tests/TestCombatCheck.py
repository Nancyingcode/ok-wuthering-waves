import unittest
from unittest.mock import Mock, call, patch

from config import config
from ok.test.TaskTestCase import TaskTestCase
from src.char.BaseChar import BaseChar
from src.Labels import Labels
from src.char.CharFactory import get_char_by_pos
from src.task.AutoCombatTask import AutoCombatTask

config['debug'] = True


def return_true():
    return True


class TestCombatCheck(TaskTestCase):
    task_class = AutoCombatTask
    config = config

    def test_in_combat_check(self):
        self.task.ensure_levitator = return_true
        self.task.do_reset_to_false()
        self.set_image('tests/images/in_combat.png')
        in_combat = self.task.in_combat()
        # self.task.screenshot('in_combat.png', show_box=True)
        # time.sleep(1)
        self.assertTrue(in_combat)

    def test_4k_combat_check(self):
        self.task.ensure_levitator = return_true
        self.task.do_reset_to_false()
        self.set_image("ok_templates/57d8d801-BitBlt_True_3840x2160_1759986393607.1733_original.png")
        in_combat = self.task.in_combat()
        # self.task.screenshot('in_combat4k.png', show_box=True)
        # time.sleep(1)
        self.assertTrue(in_combat)

    def test_not_in_combat_check(self):
        self.task.ensure_levitator = return_true
        self.task.do_reset_to_false()
        self.set_image('tests/images/in_combat3.png')
        in_combat = self.task.in_combat()
        self.assertFalse(in_combat)

    def test_target_box_short(self):
        self.set_image('ok_templates/25.png')
        self.task.chars = [BaseChar(self.task, 0)]
        self.task.chars[0].is_current_char = True
        self.assertFalse(self.task.has_target())

        self.task.chars[0].target_box_short_combat_check = True
        self.assertTrue(self.task.has_target())
        self.assertTrue(BaseChar(self.task, 0).has_short_action())

    def test_lucilla_enables_target_box_short_combat_check_from_char_factory(self):
        class Box:
            def __init__(self, name):
                self.name = name

        class Match:
            def __init__(self, name):
                self.name = name
                self.confidence = 0.95

        class Task:
            char_config = {}

            def find_one(self, name, box=None, threshold=0.6):
                return Match(name) if name == Labels.char_lucilla else None

            def find_best_match_in_box(self, box, names, threshold=0.6):
                return Match(Labels.char_lucilla)

            def log_info(self, *args, **kwargs):
                pass

        lucilla = get_char_by_pos(Task(), Box('box_char_1'), 0, None)

        self.assertTrue(lucilla.target_box_short_combat_check)

    def test_enter_combat_loads_chars_before_target_check(self):
        task = AutoCombatTask.__new__(AutoCombatTask)
        task._abyss_force_combat_until = 0
        task._in_combat = False
        task.in_liberation = False
        task.chars = [None, None, None]
        task.config = {'Auto Target': True}
        task.target_enemy_error_notified = False
        task.find_one = lambda *args, **kwargs: False
        task.log_info = lambda *args, **kwargs: None
        order = []

        class Char:
            is_current_char = True

        def load_chars():
            order.append('load_chars')
            task.chars = [Char()]
            return True

        def has_target():
            order.append(('has_target', task.get_current_char() is not None))
            return True

        task.load_chars = load_chars
        task.has_target = has_target

        self.assertTrue(task.do_check_in_combat(False))
        self.assertEqual(order, ['load_chars', ('has_target', True)])

    def test_in_combat_retarget_with_health_bar_extends_timeout(self):
        task = AutoCombatTask.__new__(AutoCombatTask)
        task._abyss_force_combat_until = 0
        task._in_combat = True
        task.in_liberation = False
        task.scene = type('Scene', (), {'in_combat': lambda *args, **kwargs: None, 'set_in_combat': lambda *args, **kwargs: True})()
        task.check_f_break = lambda: None
        task.get_current_char = lambda: None
        task.on_combat_check = lambda: True
        task.has_target = lambda: False
        task.combat_end_condition = None
        task.check_health_bar = lambda: True
        task.target_enemy_time_out = 3

        calls = []
        task.target_enemy = lambda wait, time_out, check_health: calls.append((wait, time_out, check_health)) or True

        result = task.do_check_in_combat(False)
        self.assertTrue(result)
        self.assertEqual(calls, [(True, 30, True)])

    def test_in_combat_retarget_without_health_bar_uses_default_timeout(self):
        task = AutoCombatTask.__new__(AutoCombatTask)
        task._abyss_force_combat_until = 0
        task._in_combat = True
        task.in_liberation = False
        task.scene = type('Scene', (), {'in_combat': lambda *args, **kwargs: None, 'set_in_combat': lambda *args, **kwargs: True})()
        task.check_f_break = lambda: None
        task.get_current_char = lambda: None
        task.on_combat_check = lambda: True
        task.has_target = lambda: False
        task.combat_end_condition = None
        task.check_health_bar = lambda: False
        task.target_enemy_time_out = 3
        task.should_check_monthly_card = lambda: False
        task.reset_to_false = lambda reason: False

        calls = []
        task.target_enemy = lambda wait, time_out, check_health: calls.append((wait, time_out, check_health)) or False

        result = task.do_check_in_combat(False)
        self.assertFalse(result)
        self.assertEqual(calls, [(True, 3, False)])


class TestRetargetFrameOrder(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch('src.combat.CombatCheck.time')).monotonic
        self.clock.return_value = 0.0
        self.events = Mock()
        self.task = AutoCombatTask.__new__(AutoCombatTask)
        self.task._executor = self.events
        self.task.is_browser = lambda: False
        self.task.has_target = self.events.has_target
        self.task.has_target.side_effect = [False, True]
        self.task.middle_click = self.events.middle_click
        self.task.middle_click.return_value = True
        self.events.sleep.side_effect = self.advance
        self.task.should_check_monthly_card = Mock(return_value=True)

    def advance(self, seconds):
        self.clock.return_value += seconds

    def test_pc_checks_a_fresh_frame_without_reentering_monthly_card_detection(self):
        self.assertTrue(self.task.target_enemy(time_out=1))
        self.assertEqual(self.events.mock_calls, [
            call.has_target(), call.middle_click(interval=0.45), call.sleep(0.2),
            call.next_frame(time_out=0.8), call.has_target(),
        ])
        self.task.should_check_monthly_card.assert_not_called()

    def test_throttled_click_refreshes_without_sleep(self):
        self.task.middle_click.return_value = False
        self.assertTrue(self.task.target_enemy(time_out=1))
        self.events.sleep.assert_not_called()
        self.events.next_frame.assert_called_once_with(time_out=1)

    def test_short_budget_expires_without_another_click_or_stale_frame_check(self):
        self.assertFalse(self.task.target_enemy(time_out=0.1))
        self.events.sleep.assert_called_once_with(0.1)
        self.events.next_frame.assert_not_called()
        self.task.has_target.assert_called_once_with()
        self.task.middle_click.assert_called_once()

    def test_capture_timeout_does_not_reuse_previous_frame(self):
        self.events.next_frame.return_value = None
        self.assertFalse(self.task.target_enemy(time_out=0.5))
        self.events.next_frame.assert_called_once_with(time_out=0.3)
        self.task.has_target.assert_called_once_with()

    def test_browser_keeps_original_click_and_check_order(self):
        self.task.is_browser = lambda: True
        self.assertTrue(self.task.target_enemy(time_out=1))
        self.assertEqual(self.events.mock_calls, [
            call.has_target(), call.middle_click(interval=0.2), call.has_target(),
        ])

    def test_monthly_card_does_not_reenter_combat_check(self):
        self.task.in_sleep_check = True
        self.task.in_combat = Mock()
        self.assertEqual(self.task.check_for_monthly_card(), 0)
        self.task.in_combat.assert_not_called()

    def test_target_enemy_breaks_early_when_health_bar_disappears(self):
        self.task.has_target.side_effect = None
        self.task.has_target.return_value = False
        self.task.check_health_bar = lambda: False
        self.assertFalse(self.task.target_enemy(time_out=30, check_health=True))
        self.assertGreater(self.clock.return_value, 1.2)
        self.assertLess(self.clock.return_value, 3.0)


if __name__ == '__main__':
    unittest.main()

