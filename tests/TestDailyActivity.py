import unittest
from unittest.mock import Mock, call, patch

from ok import Box, TaskDisabledException
from src.task.DailyTask import ADDITIONAL_TASKS, AUTO_FARM_NIGHTMARE_NEST, DailyTask
from src.task.ForgeryTask import ForgeryTask
from src.task.NightmareNestTask import NightmareNestTask
from src.task.WWOneTimeTask import WWOneTimeTask


class TestDailyActivity(unittest.TestCase):
    def setUp(self):
        task = self.task = DailyTask.__new__(DailyTask)
        task.tr = str
        for name in ('log_info', 'log_warning', 'log_debug', 'openF2Book', 'click', 'info_set', 'ocr'):
            setattr(task, name, Mock())
        task.wait_until = Mock(side_effect=self.wait_for_frames)

    @staticmethod
    def wait_for_frames(condition, **kwargs):
        for _ in range(4):
            result = condition()
            if result:
                return result

    @staticmethod
    def boxes(*values):
        return [Box(360, 900, 40, 35, name=value) for value in values]

    def test_completion_preserves_points_above_reward_threshold_and_real_zero(self):
        for score in (0, 20, 99, 100, 120, 140):
            with self.subTest(score=score):
                score_boxes = self.boxes(f' {score} ')
                self.task.ocr.side_effect = [self.boxes('40/180'), score_boxes, score_boxes, score_boxes]
                self.assertEqual(self.task.open_daily(), (40, score >= 100))
                self.task.info_set.assert_called_with('total daily points', score)
                self.task.log_warning.assert_not_called()

    def test_activity_reader_rejects_missing_split_and_malformed_values(self):
        for values in ([], ['100', '120'], ['2', '0'], ['-', '0'], ['20/100'], ['1000'], ['00'], ['O'], ['-1']):
            with self.subTest(values=values):
                self.task.ocr.return_value = self.boxes(*values)
                self.assertIsNone(self.task._read_daily_points())
        self.task.ocr.assert_called_with(0.175, 0.82, 0.285, 0.885, threshold=0.8)

    def test_legacy_integer_reader_still_returns_an_integer(self):
        for values, expected in (([], 0), (['120'], 120)):
            with self.subTest(values=values):
                self.task.ocr.return_value = self.boxes(*values)
                self.assertEqual(self.task.get_total_daily_points(), expected)

    def test_recheck_vetoes_truncated_zero_and_waits_for_the_full_value(self):
        for actual in ('20', '100', '120'):
            with self.subTest(actual=actual):
                self.task.ocr.reset_mock()
                self.task.ocr.side_effect = [self.boxes(value) for value in ('0', '0', actual, actual, actual, actual)]
                self.assertEqual(self.task._wait_for_daily_points(), int(actual))
                recheck = self.task.ocr.call_args_list[2]
                self.assertLess(recheck.args[0], self.task.ocr.call_args_list[0].args[0])
                self.assertIn('frame_processor', recheck.kwargs)

    def test_unconfirmed_activity_is_unknown_even_when_waveplates_are_zero(self):
        for frames in (['20', None, '20', None], ['0', '20', '0', '20'], ['0', '0', '20', '0', '0', '20']):
            with self.subTest(frames=frames):
                readings = [self.boxes(value) if value is not None else [] for value in frames]
                self.task.ocr.side_effect = [self.boxes('0/180'), *readings]
                self.assertEqual(self.task.open_daily(), (0, None))
                self.task.info_set.assert_called_with('total daily points', '?')
                self.task.wait_until.assert_called_with(unittest.mock.ANY, time_out=5, settle_time=0)

    def test_unreadable_waveplates_are_not_a_fresh_budget(self):
        for progress in ([], self.boxes('40/180', '80/180'), self.boxes('200/180'), self.boxes('x/180')):
            with self.subTest(progress=progress):
                self.task.ocr.side_effect = [[], progress] + [self.boxes('20')] * 3
                self.assertEqual(self.task.open_daily(), (None, False))
                self.task.click.assert_called_with(0.974, 0.6, after_sleep=1)
                self.task.info_set.assert_any_call('current daily progress', '?')

    def run_daily(self, progress, additional_tasks=(), target='Forgery Challenge', battle_pass=True):
        task = self.task
        task.support_tasks = ['Tacet Suppression', 'Forgery Challenge', 'Simulation Challenge']
        task.config = {'Which to Farm': target, 'Farm Nightmare Nest for Daily Echo': True,
                       ADDITIONAL_TASKS: additional_tasks}
        actions = Mock()
        for name in ('validate_additional_tasks', 'ensure_main', 'leave_realm_after_login', 'open_daily',
                     'claim_daily', 'claim_mail', 'sleep', 'claim_battle_pass', 'run_additional_tasks',
                     'run_task_by_class'):
            setattr(task, name, getattr(actions, name))
        task.get_task_by_class = {NightmareNestTask: actions.nest, ForgeryTask: actions.forgery}.__getitem__
        actions.open_daily.return_value = progress
        actions.claim_battle_pass.return_value = battle_pass
        with patch.object(WWOneTimeTask, 'run'), patch('src.task.BaseWWTask.og'):
            task.run()
        return actions

    def test_unknown_or_completed_activity_skips_optional_farming_and_keeps_claim_order(self):
        for ready in (None, True):
            with self.subTest(ready=ready):
                actions = self.run_daily((0, ready))
                self.assertEqual(actions.mock_calls, [
                    call.validate_additional_tasks(), call.ensure_main(time_out=180), call.leave_realm_after_login(),
                    call.open_daily(), call.claim_daily(), call.claim_mail(), call.sleep(1),
                    call.claim_battle_pass(), call.run_additional_tasks(),
                ])

    def test_unsupported_target_never_defaults_to_simulation(self):
        actions = self.run_daily((0, False), target='Cultivation Target')
        actions.nest.run_capture_mode.assert_not_called()
        actions.forgery.farm_forgery.assert_not_called()
        actions.claim_daily.assert_called_once_with()
        actions.claim_mail.assert_called_once_with()
        self.task.log_warning.assert_called_once()

    def test_unsupported_target_keeps_explicit_nest_selection(self):
        actions = self.run_daily((0, False), [AUTO_FARM_NIGHTMARE_NEST], target='unknown')
        actions.run_task_by_class.assert_called_once_with(NightmareNestTask)
        actions.claim_daily.assert_called_once_with()

    def test_nightmare_restores_existing_override_on_cancel_without_recovery(self):
        task = self.task
        original = Mock()
        nest = Mock(ensure_main=original)
        task.get_task_by_class = Mock(return_value=nest)
        task.ensure_main = Mock()
        task.run_task_by_class = Mock(side_effect=TaskDisabledException())

        with self.assertRaises(TaskDisabledException):
            task._run_daily_nightmare(True)

        task.get_task_by_class.assert_called_once_with(NightmareNestTask)
        self.assertIs(nest.ensure_main, original)
        task.ensure_main.assert_not_called()

    def test_nightmare_restores_class_method_after_capture_error(self):
        task = self.task
        nest = NightmareNestTask.__new__(NightmareNestTask)
        nest.run_capture_mode = Mock(side_effect=RuntimeError('capture failed'))
        task.get_task_by_class = Mock(return_value=nest)
        task.ensure_main = Mock()
        task.log_error = Mock()
        task.screenshot = Mock()

        task._run_daily_nightmare(False)

        task.get_task_by_class.assert_called_once_with(NightmareNestTask)
        self.assertNotIn('ensure_main', nest.__dict__)
        task.ensure_main.assert_called_once_with(time_out=180)

    def test_skipped_battle_pass_warns_after_additional_tasks_without_reporting_success(self):
        actions = self.run_daily((180, True), battle_pass=False)
        actions.run_additional_tasks.assert_called_once_with()
        self.task.log_info.assert_not_called()
        self.task.log_warning.assert_called_once_with(unittest.mock.ANY, notify=True)

    def test_detected_battle_pass_preserves_completion_notification(self):
        self.run_daily((180, True))
        self.task.log_warning.assert_not_called()
        self.task.log_info.assert_called_once_with('Daily Task Completed', notify=True)

    def test_unknown_waveplates_skip_stamina_farming(self):
        actions = self.run_daily((None, False))
        actions.forgery.farm_forgery.assert_not_called()
        actions.claim_daily.assert_called_once_with()

    def test_confirmed_incomplete_daily_farms_nest_before_using_remaining_budget(self):
        actions = self.run_daily((40, False))
        actions.assert_has_calls([
            call.nest.run_capture_mode(),
            call.forgery.farm_forgery(daily=True, used_stamina=40, config=self.task.config),
            call.sleep(4), call.claim_daily(),
        ])

    def test_explicit_all_nests_remains_independent_of_unreadable_activity(self):
        actions = self.run_daily((0, None), [AUTO_FARM_NIGHTMARE_NEST])
        actions.run_task_by_class.assert_called_once_with(NightmareNestTask)
        actions.nest.run_capture_mode.assert_not_called()
        actions.forgery.farm_forgery.assert_not_called()


class TestBattlePass(unittest.TestCase):
    def setUp(self):
        task = self.task = DailyTask.__new__(DailyTask)
        task.tr = str
        for name in ('log_info', 'log_warning', 'sleep', 'ensure_main', 'send_key_down', 'send_key_up',
                     'click_relative', 'click'):
            setattr(task, name, Mock())
        task._executor = Mock()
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

    def test_cancellation_during_reward_ocr_blocks_confirm_and_further_input(self):
        task = self.task
        task._open_battle_pass = Mock(return_value=True)

        def read_dialog(*args, **kwargs):
            if task.ocr.call_count == 1:
                return []
            task.executor.check_enabled.side_effect = TaskDisabledException()
            return self.popup

        task.ocr.side_effect = read_dialog
        with self.assertRaises(TaskDisabledException):
            task.claim_battle_pass()
        task.click.assert_not_called()
        self.assertEqual(task.click_relative.call_count, 3)
        task.ensure_main.assert_not_called()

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
