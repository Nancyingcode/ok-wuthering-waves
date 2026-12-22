import unittest
from unittest.mock import Mock, call, patch

from ok import Box, TaskDisabledException
from src.task.DailyTask import CLAIM_FREE_EVENT_GIFTS, DailyTask
from src.task.WWOneTimeTask import WWOneTimeTask


def text(label, x, y):
    return Box(x - 38, y - 12, 76, 24, name=label)


HEADER = text('推荐活动', 159, 68)
GIFT = text('旷野赠礼', 223, 734)
TITLE = text(GIFT.name, 1779, 172)
AVAILABLE = text('可领取', 1141, 587)
LOCKED = text('待签到', 1351, 588)
FREE = text('免费领取', 1676, 988)
REWARD = text('获得', 960, 277)


class TestVersionRewards(unittest.TestCase):
    def setUp(self):
        executor = Mock()
        executor.method.width, executor.method.height = 1920, 1080
        executor.device_manager.supported_ratio = 16 / 9
        executor.global_config.get_config.return_value = {}
        self.task = task = DailyTask(executor, None)
        task.config = {}
        task.tr = str
        self.actions = Mock()
        for name in ('send_key', 'click', 'back', 'ensure_main', 'sleep', 'leave_realm_after_login', 'open_daily',
                     'claim_daily', 'claim_mail', 'claim_battle_pass', 'run_additional_tasks'):
            setattr(task, name, getattr(self.actions, name))
        task.open_daily.return_value = (None, None)
        task.ocr = Mock()
        task.info_set = Mock()
        task.log_info = Mock()
        task.log_warning = Mock()
        task.calculate_color_percentage = Mock(return_value=0)

    def run_daily(self):
        with patch.object(WWOneTimeTask, 'run'), patch('src.task.BaseWWTask.og'):
            self.task.run()

    def test_only_explicit_opt_in_changes_daily(self):
        self.assertIs(self.task.default_config[CLAIM_FREE_EVENT_GIFTS], False)
        for config in ({}, {CLAIM_FREE_EVENT_GIFTS: False}, {CLAIM_FREE_EVENT_GIFTS: 'false'}):
            with self.subTest(config=config):
                self.actions.reset_mock()
                self.task.config = config
                self.run_daily()
                self.task.ocr.assert_not_called()
                self.assertEqual(self.actions.mock_calls, [
                    call.ensure_main(time_out=180), call.leave_realm_after_login(), call.open_daily(),
                    call.claim_daily(), call.claim_mail(), call.sleep(1), call.claim_battle_pass(),
                    call.run_additional_tasks(),
                ])

    def test_check_in_before_activity_keeps_single_mail_and_battle_pass_order(self):
        self.task.config[CLAIM_FREE_EVENT_GIFTS] = True
        self.task.ocr.side_effect = [
            [HEADER, GIFT], [HEADER, TITLE, AVAILABLE, LOCKED], [REWARD], [HEADER, GIFT]]
        self.run_daily()
        self.assertEqual(self.actions.mock_calls, [
            call.ensure_main(time_out=180), call.leave_realm_after_login(), call.send_key('f1', after_sleep=1.5),
            call.click(GIFT, after_sleep=1.2), call.click(AVAILABLE, after_sleep=1.5), call.back(after_sleep=1),
            call.ensure_main(time_out=20), call.open_daily(), call.claim_daily(), call.claim_mail(), call.sleep(1),
            call.claim_battle_pass(), call.run_additional_tasks(),
        ])
        self.task.log_warning.assert_not_called()

    def test_reordered_list_uses_fresh_coordinates_and_skips_visited_gifts(self):
        first = text('Login Gifts', 223, 315)
        moved = text(GIFT.name, 223, 456)
        free = text('Claim for Free', 1676, 988)
        self.task.ocr.side_effect = [
            [text('Featured Events', 159, 68), first, GIFT],
            [HEADER, text(first.name, 1779, 172), free], [text('Items Obtained', 960, 277)],
            [HEADER, first, moved], [HEADER, TITLE, FREE], [REWARD], [HEADER, moved, first],
        ]
        self.task.claim_free_event_gifts()
        self.assertEqual([c.args[0] for c in self.task.click.call_args_list], [first, free, moved, FREE])
        self.assertIs(self.task.click.call_args_list[2].args[0], moved)
        self.assertEqual(self.task.back.call_count, 2)
        self.task.log_warning.assert_not_called()

    def test_missing_or_ambiguous_event_page_blocks_navigation(self):
        for screen in ([], [GIFT], [HEADER, HEADER, GIFT], [HEADER, GIFT, GIFT], [HEADER, GIFT, REWARD],
                       [HEADER, text('付费赠礼', 223, 400)], [HEADER, text('Login', 223, 400)],
                       [HEADER, text('版本赠礼', 467, 898)]):
            with self.subTest(screen=screen):
                self.task.ocr.return_value = screen
                self.task._check_event_gifts()
                self.task.click.assert_not_called()

    def test_detail_requires_same_page_and_unique_matching_title(self):
        for screen in ([TITLE, FREE], [HEADER, FREE], [HEADER, TITLE, TITLE, FREE],
                       [HEADER, text('其他赠礼', 1779, 172), FREE], [HEADER, GIFT, FREE]):
            with self.subTest(screen=screen):
                self.task.ocr.return_value = screen
                self.assertFalse(self.task._claim_event_gift(GIFT.name))
                self.task.click.assert_not_called()

    def test_paid_exchange_selection_or_confirmation_blocks_both_gift_types(self):
        for restriction in ('购买', '消耗星声', '充值', '需付費', '自选', '兌換', '补签', '确认', '取消', '￥6',
                            'Purchase', 'Spend', 'Select one', 'Choose', 'Exchange', 'Redeem', 'Top Up', 'Paid'):
            for buttons in ([FREE], [AVAILABLE, LOCKED]):
                with self.subTest(restriction=restriction, buttons=buttons):
                    self.task.ocr.return_value = [HEADER, TITLE, *buttons, text(restriction, 1024, 512)]
                    self.task._claim_event_gift(GIFT.name)
                    self.task.click.assert_not_called()

    def test_no_generic_duplicate_misplaced_or_uncorroborated_claims(self):
        for buttons in ([AVAILABLE], [LOCKED], [AVAILABLE, text('待签到', 1351, 750)],
                        [AVAILABLE, LOCKED, FREE], [FREE, FREE], [FREE, text('Claim', 1024, 512)],
                        [text('领取', 1676, 988)], [text('Claim', 1676, 988)], [text('全部领取', 1676, 988)],
                        [text('前往免费领取', 1676, 988)], [text('免费领取', 1676, 845)],
                        [FREE, text('60', 1540, 988)], [text('已领取', 1141, 587), LOCKED]):
            with self.subTest(buttons=buttons):
                self.task.ocr.return_value = [HEADER, TITLE, *buttons]
                self.task._claim_event_gift(GIFT.name)
                self.task.click.assert_not_called()

    def test_unknown_dialog_stops_before_other_events_and_recovers(self):
        for popup in ([], [text('确定', 960, 690)], [REWARD, REWARD], [text('获得', 960, 452)],
                      [REWARD, text('消耗', 960, 690)]):
            with self.subTest(popup=popup):
                self.actions.reset_mock()
                self.task.ocr.side_effect = [
                    [HEADER, GIFT, text('签到', 223, 867)], [HEADER, TITLE, FREE], popup]
                self.task.claim_free_event_gifts()
                self.assertEqual(self.actions.mock_calls, [
                    call.send_key('f1', after_sleep=1.5), call.click(GIFT, after_sleep=1.2),
                    call.click(FREE, after_sleep=1.5), call.ensure_main(time_out=20),
                ])
                self.task.log_warning.assert_not_called()

    def test_persistent_arrow_stops_on_third_page(self):
        self.task.calculate_color_percentage.return_value = 0.65
        self.task.ocr.side_effect = [[HEADER], [HEADER, GIFT], [HEADER, TITLE, LOCKED],
                                     [HEADER, GIFT], [HEADER, GIFT]]
        self.task._check_event_gifts()
        self.assertEqual(self.task.click.call_count, 3)
        self.assertIs(self.task.click.call_args_list[1].args[0], GIFT)

    def test_changing_event_names_cannot_extend_attempt_budget(self):
        frames = []
        for index in range(9):
            name = f'签到{index}'
            frames.extend([[HEADER, text(name, 223, 734)], [HEADER, text(name, 1779, 172), LOCKED]])
        self.task.ocr.side_effect = frames
        self.task._check_event_gifts()
        self.assertEqual(self.task.click.call_count, 8)

    def test_ocr_failure_recovers_and_continues_daily(self):
        self.task.config[CLAIM_FREE_EVENT_GIFTS] = True
        self.task.ocr.side_effect = RuntimeError('unavailable')
        self.run_daily()
        self.task.log_warning.assert_called_once()
        self.task.click.assert_not_called()
        self.actions.assert_has_calls([call.ensure_main(time_out=20), call.open_daily()])
        self.task.claim_mail.assert_called_once_with()

    def test_cancellation_during_claim_stops_without_any_cleanup_input(self):
        self.task.config[CLAIM_FREE_EVENT_GIFTS] = True
        self.task.ocr.side_effect = [[HEADER, GIFT], [HEADER, TITLE, FREE], TaskDisabledException()]
        with self.assertRaises(TaskDisabledException):
            self.run_daily()
        self.task.ensure_main.assert_called_once_with(time_out=180)
        self.task.back.assert_not_called()
        self.task.open_daily.assert_not_called()
        self.task.claim_mail.assert_not_called()
        self.task.log_warning.assert_not_called()

    def test_cancellation_during_ocr_prevents_click_on_its_result(self):
        def read_detail(**kwargs):
            self.task.executor.check_enabled.side_effect = TaskDisabledException()
            return [HEADER, TITLE, FREE]

        self.task.ocr.side_effect = read_detail
        with self.assertRaises(TaskDisabledException):
            self.task._claim_event_gift(GIFT.name)
        self.task.click.assert_not_called()
