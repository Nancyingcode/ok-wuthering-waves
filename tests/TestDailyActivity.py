import unittest
from unittest.mock import Mock, call

from ok import Box
from src.task.DailyTask import DailyTask


class TestBattlePass(unittest.TestCase):
    def setUp(self):
        task = self.task = DailyTask.__new__(DailyTask)
        task.tr = str
        for name in ('log_info', 'log_warning', 'sleep', 'ensure_main', 'send_key_down', 'send_key_up',
                     'click_relative', 'click'):
            setattr(task, name, Mock())
        task.in_team = Mock(return_value=(False, -1, 1))
        task.in_world = Mock(return_value=False)
        task.box_of_screen = lambda x, y, x2, y2: Box(
            round(x * 1920), round(y * 1080), round((x2 - x) * 1920), round((y2 - y) * 1080))
        task.wait_until = Mock(side_effect=lambda condition, **kwargs: any(condition() for _ in range(4)))
        self.level = [Box(480, 190, 90, 35, name='0/1000')]
        self.title = Box(920, 255, 80, 40, name='获得')
        self.unlock = Box(580, 950, 130, 50, name='立即解锁')
        self.confirm = Box(1240, 950, 70, 50, name='确定')
        self.popup = [self.title, self.unlock, self.confirm]
        task.ocr = Mock(return_value=self.level)

    def test_pc_rewards_require_page_marker(self):
        task = self.task
        task.ocr.return_value = []
        self.assertFalse(task.claim_battle_pass())
        task.click_relative.assert_called_once_with(0.86, 0.05)
        task.click_relative.reset_mock()
        task.ocr.return_value = self.level
        self.assertTrue(task.claim_battle_pass())
        self.assertEqual(task.click_relative.call_count, 5)
        task.click.assert_not_called()
        for wait in task.wait_until.call_args_list:
            self.assertNotIn('post_action', wait.kwargs)
            self.assertEqual(wait.kwargs['settle_time'], 1)

    def test_world_numbers_and_unexpected_opening_popup_block_claims(self):
        task = self.task
        task.in_world.return_value = True
        self.assertFalse(task.claim_battle_pass())
        task.in_world.return_value = False
        task.ocr.return_value = self.popup
        self.assertFalse(task.claim_battle_pass())
        self.assertEqual(task.click_relative.call_args_list, [call(0.86, 0.05)] * 2)
        task.click.assert_not_called()

    def test_interruption_releases_alt(self):
        self.task.sleep.side_effect = InterruptedError
        with self.assertRaises(InterruptedError):
            self.task.claim_battle_pass()
        self.task.send_key_up.assert_called_once_with('alt')
        self.task.click_relative.assert_not_called()

    def test_purchase_prompt_before_first_claim_blocks_input(self):
        task = self.task
        task._open_battle_pass = Mock(return_value=True)
        task.ocr.return_value = [Box(1240, 950, 140, 50, name='确定购买')]
        self.assertFalse(task.claim_battle_pass())
        task.click_relative.assert_called_once_with(0.04, 0.3, after_sleep=1)
        task.click.assert_not_called()

    def test_reward_requires_unique_heading_and_exact_buttons_in_position(self):
        title, unlock, confirm = self.popup
        for screen in ([], [title, confirm], [unlock, confirm], [title, unlock],
                       [*self.popup, title], [*self.popup, unlock], [*self.popup, confirm],
                       [title, unlock, Box(1240, 950, 70, 50, name='确定购买')],
                       [title, unlock, Box(740, 950, 70, 50, name='确定')],
                       [title, Box(1190, 950, 130, 50, name='立即解锁'), confirm],
                       [Box(920, 700, 80, 40, name='获得'), unlock, confirm],
                       [Box(920, 255, 80, 40, name='解锁确认'), unlock, confirm],
                       [*self.popup, Box(800, 440, 150, 30, name='消耗星声')],
                       [*self.popup, Box(800, 440, 150, 30, name='取消')]):
            with self.subTest(screen=screen):
                self.assertIsNone(self.task._battle_pass_reward_confirm(screen))

    def test_delayed_reward_confirmed_once_before_return_to_world(self):
        task = self.task
        task._open_battle_pass = Mock(return_value=True)
        task.battle_pass_open = Mock(side_effect=[True, False, True])
        mission = [Box(600, 300, 260, 40, name='累计消耗180点结晶波片')]
        task.ocr.side_effect = [mission, [], [], self.popup, self.popup, []]
        self.assertTrue(task.claim_battle_pass())
        task.click.assert_called_once_with(self.confirm, after_sleep=0.5)
        task.ensure_main.assert_called_once()
        self.assertEqual(task.click_relative.call_count, 4)

    def test_stuck_reward_does_not_repeat_confirmation_or_send_second_claim(self):
        task = self.task
        task._open_battle_pass = Mock(return_value=True)
        task.ocr.side_effect = [[]] + [self.popup] * 4
        self.assertFalse(task.claim_battle_pass())
        task.click.assert_called_once_with(self.confirm, after_sleep=0.5)
        self.assertEqual(task.click_relative.call_count, 3)
        task.log_warning.assert_called_once()
        task.ensure_main.assert_called_once()

    def test_incomplete_dialog_blocks_claim_even_with_visible_experience(self):
        task = self.task
        task._open_battle_pass = Mock(return_value=True)
        task.battle_pass_open = Mock(return_value=True)
        dialog = [self.title, self.unlock, *self.level]
        task.ocr.side_effect = [[]] + [dialog] * 4
        self.assertFalse(task.claim_battle_pass())
        task.battle_pass_open.assert_not_called()
        task.click.assert_not_called()
        self.assertEqual(task.click_relative.call_count, 3)

    def test_missing_page_after_tab_switch_blocks_second_claim(self):
        task = self.task
        task._open_battle_pass = Mock(return_value=True)
        task.ocr.return_value = []
        self.assertFalse(task.claim_battle_pass())
        self.assertEqual(task.click_relative.call_count, 3)
        task.log_warning.assert_called_once()
        task.ensure_main.assert_called_once()
