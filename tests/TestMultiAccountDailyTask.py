import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import src.task.MultiAccountDailyTask as multi_account_module
from ok import Box
from ok.task.exceptions import TaskDisabledException, WaitFailedException
from src.task.BaseWWTask import LOGIN_TEXTS
from src.task.MultiAccountDailyTask import (
    CONTINUE_PROMPT_PATTERN,
    MultiAccountDailyTask,
    account_pattern,
    normalize_account_name,
)


class FakeComboTask:
    """只提供 ComboBox 选号路径用到的方法；ocr/click 被调用即失败，确保不会走 OCR 点击。"""

    class FakeExecutor:
        def get_task_by_class(self, task_class):
            return None

    executor = FakeExecutor()
    _is_done = MultiAccountDailyTask._is_done
    _select_account_by_combo = MultiAccountDailyTask._select_account_by_combo

    def __init__(self, done=()):
        self.done_set = {normalize_account_name(name) for name in done}
        self.all_accounts = set()

    def _login_combo(self):
        return 1

    def ocr(self, *args, **kwargs):
        raise AssertionError('ComboBox path must not use OCR')

    def click(self, *args, **kwargs):
        raise AssertionError('ComboBox path must not click account items')

    def info_set(self, *args):
        pass

    def log_info(self, *args):
        pass

    def tr(self, message):
        return message


class TestMultiAccountDailyTask(unittest.TestCase):

    def test_account_dropdown_accepts_multiple_login_text_matches(self):
        account_box = Box(400, 430, 200, 30, name='137****2649')

        class FakeTask:
            def ocr(self):
                return []

            def find_boxes(self, texts, match):
                if match == account_pattern:
                    return [account_box]
                if match == LOGIN_TEXTS:
                    return [object(), object()]
                return []

        self.assertIs(MultiAccountDailyTask.do_find_account_drop_down(FakeTask()), account_box)

    def test_account_name_normalization_groups_common_ocr_variants(self):
        self.assertEqual(
            normalize_account_name("cc****33@demo.com.hk"),
            normalize_account_name("cc****33@dem0.com.hk"),
        )
        self.assertEqual(
            normalize_account_name("bb****02@example.com"),
            normalize_account_name("bb****02@example.con"),
        )

    def test_click_account_list_selects_visible_third_account_after_first_two_are_done(self):
        names = ['aa****01@example.com', 'bb****02@example.com', 'cc****03@example.com.hk']
        task = FakeComboTask(done=names[:2])
        task.ocr = Mock(return_value=[Box(400, y, 200, 30, name=name) for y, name in
                                      enumerate([names[0], *names], start=430)])
        task.click = Mock()

        selected = MultiAccountDailyTask._click_account_in_list(task, set())

        self.assertEqual(selected, names[2])
        task.click.assert_called_once_with(task.ocr.return_value[-1], after_sleep=2)

    def test_combo_selection_picks_first_undone_account_including_unmasked_names(self):
        selected = []
        items = ["aa****01@example.com", "Display Name", "bb****02@example.com"]
        with patch.object(multi_account_module, 'combo_items', return_value=items), \
                patch.object(multi_account_module, 'combo_selected_item', return_value=items[1]), \
                patch.object(multi_account_module, 'select_combo_item',
                             side_effect=lambda combo, index: selected.append(index) or True):
            task = FakeComboTask(done=["aa****01@example.com"])
            account = MultiAccountDailyTask._select_account_by_combo(task, 1)

        self.assertEqual(account, "Display Name")
        self.assertEqual(selected, [1])
        self.assertEqual(task.all_accounts, {normalize_account_name(name) for name in items})

    def test_combo_selection_returns_none_when_every_account_is_done(self):
        items = ["aa****01@example.com", "Display Name"]
        with patch.object(multi_account_module, 'combo_items', return_value=items), \
                patch.object(multi_account_module, 'select_combo_item') as select:
            account = MultiAccountDailyTask._select_account_by_combo(FakeComboTask(done=items), 1)

        self.assertIsNone(account)
        select.assert_not_called()

    def test_combo_selection_raises_when_selection_does_not_stick(self):
        with patch.object(multi_account_module, 'combo_items', return_value=["aa****01@example.com"]), \
                patch.object(multi_account_module, 'select_combo_item', return_value=False):
            with self.assertRaises(WaitFailedException):
                MultiAccountDailyTask._select_account_by_combo(FakeComboTask(), 1)

    def test_select_and_login_ends_sweep_through_combo_without_ocr(self):
        with patch.object(multi_account_module, 'combo_items', return_value=["aa****01@example.com"]):
            task = FakeComboTask(done=["aa****01@example.com"])
            self.assertIsNone(MultiAccountDailyTask._select_and_login_account(task))

    def test_detect_current_account_prefers_combo_selection(self):
        with patch.object(multi_account_module, 'combo_selected_item', return_value="Display Name"):
            account = MultiAccountDailyTask._detect_current_account_from_login(FakeComboTask())

        self.assertEqual(account, "Display Name")


class TestAccountSweep(unittest.TestCase):
    first = 'aa****01@example.com'
    target = 'bb****02@example.com'

    def make_task(self):
        task = Mock()
        task.hwnd = None
        task.logged_in = True
        task.tr = str
        task.done_set = {normalize_account_name(self.first)}
        task.all_accounts = set()
        task.executor.get_task_by_class.return_value.enabled = True
        task.find_account_drop_down.return_value = Box(400, 430, 200, 30, name=self.first)
        task.do_find_account_drop_down.return_value = None
        task.wait_until.side_effect = lambda condition, **kwargs: condition()
        task.ocr.return_value = [Box(400, 470, 200, 30, name=self.target)]
        task._detect_current_account_from_login.return_value = self.target
        for method in (MultiAccountDailyTask._is_done, MultiAccountDailyTask._same_account,
                       MultiAccountDailyTask._login_combo, MultiAccountDailyTask._select_account_by_combo,
                       MultiAccountDailyTask._click_account_in_list, MultiAccountDailyTask._select_account_by_ocr):
            setattr(task, method.__name__, method.__get__(task))
        return task

    def assert_no_login(self, task):
        task._click_login_button.assert_not_called()
        task.ensure_main.assert_not_called()
        task.send_key.assert_not_called()
        task.update_capture.assert_not_called()
        self.assertTrue(task.logged_in)
        mouse = task.executor.get_task_by_class.return_value
        mouse.disable.assert_called_once_with()
        mouse.enable.assert_called_once_with()

    def test_unreadable_initial_account_stops_before_switching(self):
        task = self.make_task()
        task._detect_current_account_from_login.return_value = None
        task._select_and_login_account.return_value = None
        with patch.object(multi_account_module.WWOneTimeTask, 'run'), self.assertRaises(WaitFailedException):
            MultiAccountDailyTask.run(task)
        task._mark_done.assert_not_called()
        task._select_and_login_account.assert_not_called()

    def test_selection_ends_the_sweep_once_every_detected_account_is_done(self):
        task = self.make_task()
        task.done_set.add(normalize_account_name(self.target))

        self.assertIsNone(MultiAccountDailyTask._select_and_login_account(task))

        task.click.assert_called_once_with(task.find_account_drop_down.return_value, after_sleep=2)
        self.assert_no_login(task)

    def test_selection_still_fails_when_no_account_is_readable(self):
        for boxes in ([], [Box(400, 470, 200, 30, name='****')],
                      [Box(400, 470, 200, 30, name=self.target, confidence=0.3)]):
            with self.subTest(boxes=boxes):
                task = self.make_task()
                task.all_accounts.update(task.done_set)
                task.ocr.return_value = boxes
                with self.assertRaises(WaitFailedException):
                    MultiAccountDailyTask._select_and_login_account(task)
                task.click.assert_called_once_with(task.find_account_drop_down.return_value, after_sleep=2)
                self.assert_no_login(task)

    def test_dropdown_never_opens(self):
        task = self.make_task()
        task.do_find_account_drop_down.return_value = task.find_account_drop_down.return_value
        with self.assertRaises(WaitFailedException):
            MultiAccountDailyTask._select_and_login_account(task)
        self.assertEqual(task.click.call_count, 5)
        task.ocr.assert_not_called()
        self.assert_no_login(task)

    def test_stale_mismatch_cannot_authorize_login_when_remaining_attempts_fail(self):
        task = self.make_task()
        task.do_find_account_drop_down.side_effect = [None] + [task.find_account_drop_down.return_value] * 4
        task._detect_current_account_from_login.return_value = self.first
        with self.assertRaises(WaitFailedException):
            MultiAccountDailyTask._select_and_login_account(task)
        task._detect_current_account_from_login.assert_called_once_with()
        self.assert_no_login(task)

    def test_exhausted_display_mismatch_or_missing_confirmation_prevents_login(self):
        for displayed in (None, self.first):
            with self.subTest(displayed=displayed):
                task = self.make_task()
                task._detect_current_account_from_login.return_value = displayed
                with self.assertRaises(WaitFailedException):
                    MultiAccountDailyTask._select_and_login_account(task)
                self.assertEqual(task._detect_current_account_from_login.call_count, 5)
                self.assert_no_login(task)

    def test_confirmation_requires_a_unique_readable_account_on_login_panel(self):
        task = self.make_task()
        task.do_find_account_drop_down = MultiAccountDailyTask.do_find_account_drop_down.__get__(task)
        target = Box(400, 430, 200, 30, name=self.target)
        weak = Box(400, 430, 200, 30, name=self.target, confidence=0.2)
        other = Box(400, 470, 200, 30, name=self.first)
        for accounts, login in (([target, other], [True]), ([weak], [True]), ([target], [])):
            with self.subTest(accounts=accounts, login=login):
                task.find_boxes.side_effect = [accounts, login]
                self.assertIsNone(MultiAccountDailyTask._detect_current_account_from_login(task))

    def test_retry_confirms_normalized_ocr_before_desktop_login(self):
        task = self.make_task()
        del task.hwnd
        task._detect_current_account_from_login.side_effect = [self.first, 'bb****02@example.con']
        self.assertEqual(MultiAccountDailyTask._select_and_login_account(task), self.target)
        task._click_login_button.assert_called_once_with()
        task.ensure_main.assert_called_once_with(time_out=180)
        self.assertFalse(task.logged_in)
        task.update_capture.assert_not_called()
        task.executor.get_task_by_class.return_value.enable.assert_called_once_with()

    def test_explicit_child_session_skips_host_combo_and_delegates_login(self):
        task = self.make_task()
        task.hwnd = SimpleNamespace(is_child_session=True, hwnd=101)
        with patch.object(multi_account_module, 'find_login_combo') as find:
            self.assertEqual(MultiAccountDailyTask._select_and_login_account(task), self.target)
        find.assert_not_called()
        task._click_login_button.assert_not_called()
        task.ensure_main.assert_called_once_with(time_out=180)
        task.update_capture.assert_not_called()
        self.assertFalse(task.logged_in)

    def test_mock_attributes_do_not_trigger_host_lookup_or_child_session(self):
        task = self.make_task()
        task.hwnd = Mock()
        with patch.object(multi_account_module, 'find_login_combo') as find:
            self.assertEqual(MultiAccountDailyTask._select_and_login_account(task), self.target)
        find.assert_not_called()
        task._click_login_button.assert_called_once_with()

    def test_desktop_combo_confirms_actual_selection_before_login(self):
        task = self.make_task()
        task.hwnd = SimpleNamespace(hwnd=101)
        with patch.object(multi_account_module, 'find_login_combo', return_value=3) as find, \
                patch.object(multi_account_module, 'combo_items', return_value=['Display Name']), \
                patch.object(multi_account_module, 'select_combo_item', return_value=True), \
                patch.object(multi_account_module, 'combo_selected_item', return_value='Display Name'):
            self.assertEqual(MultiAccountDailyTask._select_and_login_account(task), 'Display Name')
        find.assert_called_once_with(101)
        task.ocr.assert_not_called()
        task._click_login_button.assert_called_once_with()
        task.ensure_main.assert_called_once_with(time_out=180)

    def test_combo_readback_mismatch_prevents_login(self):
        task = self.make_task()
        task._login_combo = Mock(return_value=3)
        with patch.object(multi_account_module, 'combo_items', return_value=[self.target]), \
                patch.object(multi_account_module, 'select_combo_item', return_value=True), \
                patch.object(multi_account_module, 'combo_selected_item', return_value=self.first), \
                self.assertRaises(WaitFailedException):
            MultiAccountDailyTask._select_and_login_account(task)
        self.assert_no_login(task)

    def test_cancel_restores_mouse_without_further_input(self):
        task = self.make_task()
        task.find_account_drop_down.side_effect = TaskDisabledException()
        with self.assertRaises(TaskDisabledException):
            MultiAccountDailyTask._select_and_login_account(task)
        task.click.assert_not_called()
        self.assert_no_login(task)

    def test_login_timeout_preserves_disabled_mouse_reset(self):
        task = self.make_task()
        mouse = task.executor.get_task_by_class.return_value
        mouse.enabled = False
        task.ensure_main.side_effect = WaitFailedException()
        with self.assertRaises(WaitFailedException):
            MultiAccountDailyTask._select_and_login_account(task)
        mouse.disable.assert_not_called()
        mouse.enable.assert_not_called()

    def test_desktop_login_click_uses_ocr_or_center_fallback(self):
        task = Mock()
        login = Box(900, 560, 120, 40, name='登录')
        task.find_boxes.return_value = [login]
        MultiAccountDailyTask._click_login_button(task)
        task.click.assert_called_once_with([login], after_sleep=3)
        task.click_relative.assert_not_called()

        task = Mock()
        task.find_boxes.return_value = []
        MultiAccountDailyTask._click_login_button(task)
        task.click.assert_not_called()
        task.click_relative.assert_called_once_with(0.5, 0.568, hcenter=True, vcenter=True, after_sleep=3)


class TestSwitchToLogin(unittest.TestCase):
    def make_task(self):
        task = object.__new__(MultiAccountDailyTask)
        task.tr = lambda message: message
        task.log_info = Mock()
        task.find_one = Mock(return_value=None)
        task.handle_monthly_card = Mock(return_value=False)
        task.send_key = Mock()
        task.wait_feature = Mock(return_value=Box(1738, 998, 75, 47, name='esc_setting'))
        task.in_team_and_world = Mock(return_value=True)
        task._login_combo = Mock(return_value=None)
        task.do_find_account_drop_down = Mock(return_value=None)
        task.box_of_screen = Mock(return_value=Box(352, 738, 896, 126, name='continue_prompt'))
        task.ocr = Mock(return_value=[])
        task.click = Mock()
        task.wait_in_team_and_world = Mock(return_value=True)
        task.click_relative = Mock()
        task.click_confirm = Mock(return_value=True)
        task._wait_for_login_screen = Mock()
        return task

    def test_switch_to_login_skips_esc_when_menu_is_already_open(self):
        task = self.make_task()
        task.find_one.return_value = Box(1738, 998, 75, 47, name='esc_setting')

        task._switch_to_login()

        task.send_key.assert_not_called()
        task.wait_feature.assert_not_called()
        task.click_relative.assert_called_once_with(0.04, 0.96, after_sleep=1)
        task.click_confirm.assert_called_once_with(timeout=10)
        task._wait_for_login_screen.assert_called_once_with()

    def test_switch_to_login_clears_late_monthly_card_and_retries_esc(self):
        task = self.make_task()
        # Monthly card appears right after the first ESC; cleared before retry.
        task.handle_monthly_card.side_effect = [False, True, False]
        task.wait_feature.side_effect = [None, Box(1738, 998, 75, 47, name='esc_setting')]

        task._switch_to_login()

        self.assertEqual(task.send_key.call_count, 2)
        self.assertEqual(task.handle_monthly_card.call_count, 3)
        task.click_relative.assert_called_once_with(0.04, 0.96, after_sleep=1)
        task.click_confirm.assert_called_once_with(timeout=10)
        task._wait_for_login_screen.assert_called_once_with()
        task.wait_in_team_and_world.assert_not_called()

    def test_switch_to_login_dismisses_continue_prompt_overlay_and_retries_esc(self):
        task = self.make_task()
        prompt = Box(720, 780, 160, 28, name='点击空白处继续')
        task.wait_feature.side_effect = [None, Box(1738, 998, 75, 47, name='esc_setting')]
        task.in_team_and_world.return_value = False
        task.ocr.return_value = [prompt]

        task._switch_to_login()

        task.box_of_screen.assert_called_once_with(
            0.22, 0.82, 0.78, 0.96, hcenter=True, vcenter=True, name='continue_prompt',
        )
        task.ocr.assert_called_once_with(
            box=task.box_of_screen.return_value, match=CONTINUE_PROMPT_PATTERN,
        )
        task.click.assert_called_once_with(prompt, after_sleep=1)
        task.wait_in_team_and_world.assert_called_once_with(time_out=10, raise_if_not_found=False)
        self.assertEqual(task.send_key.call_count, 2)
        task.click_relative.assert_called_once_with(0.04, 0.96, after_sleep=1)
        task._wait_for_login_screen.assert_called_once_with()

    def test_switch_to_login_retries_after_transient_ocr_miss_and_backs_out(self):
        task = self.make_task()
        prompt = Box(720, 780, 160, 28, name='点击空白处继续')
        # First fallback misses OCR and wait_in_team_and_world returns False; second catches prompt.
        task.wait_feature.side_effect = [None, None, Box(1738, 998, 75, 47, name='esc_setting')]
        task.in_team_and_world.return_value = False
        task.ocr.side_effect = [[], [prompt]]
        task.wait_in_team_and_world.side_effect = [False, True]

        task._switch_to_login()

        self.assertEqual(task.send_key.call_count, 3)
        task.wait_in_team_and_world.assert_any_call(time_out=10, raise_if_not_found=False, esc=True)
        task.click.assert_called_once_with(prompt, after_sleep=1)
        task.click_relative.assert_called_once_with(0.04, 0.96, after_sleep=1)

    def test_switch_to_login_skips_logout_click_when_already_at_login_screen(self):
        task = self.make_task()
        task.wait_feature.return_value = None
        task.in_team_and_world.return_value = False
        task.do_find_account_drop_down.return_value = Box(400, 430, 200, 30, name='137****2649')

        task._switch_to_login()

        task.click_relative.assert_not_called()
        task.click_confirm.assert_not_called()
        task._wait_for_login_screen.assert_called_once_with()

    def test_switch_to_login_retries_logout_click_when_confirm_misses_with_menu_open(self):
        task = self.make_task()
        esc_box = Box(1738, 998, 75, 47, name='esc_setting')
        # Not open initially, still visible after first missed logout click.
        task.find_one.side_effect = [None, esc_box]
        task.click_confirm.side_effect = [False, True]

        task._switch_to_login()

        self.assertEqual(task.click_relative.call_count, 2)
        self.assertEqual(task.click_confirm.call_count, 2)
        task._wait_for_login_screen.assert_called_once_with()

    def test_switch_to_login_does_not_retry_logout_after_menu_disappears(self):
        task = self.make_task()
        task.click_confirm.return_value = False

        task._switch_to_login()

        task.click_relative.assert_called_once_with(0.04, 0.96, after_sleep=1)
        task.click_confirm.assert_called_once_with(timeout=10)
        task._wait_for_login_screen.assert_called_once_with()

    def test_switch_to_login_fails_fast_when_confirm_keeps_failing_with_menu_open(self):
        task = self.make_task()
        esc_box = Box(1738, 998, 75, 47, name='esc_setting')
        task.find_one.side_effect = [None, esc_box, esc_box]
        task.click_confirm.return_value = False

        with self.assertRaises(WaitFailedException):
            task._switch_to_login()

        self.assertEqual(task.click_relative.call_count, 2)
        task._wait_for_login_screen.assert_not_called()

    def test_switch_to_login_fails_without_blind_logout_click_when_esc_never_opens(self):
        task = self.make_task()
        task.wait_feature.return_value = None

        with self.assertRaises(WaitFailedException):
            task._switch_to_login()

        self.assertEqual(task.send_key.call_count, 3)
        task.click_relative.assert_not_called()
        task.click_confirm.assert_not_called()
        task._wait_for_login_screen.assert_not_called()

    def test_continue_prompt_pattern_matches_localized_reward_prompts(self):
        for text in ('点击空白处继续', '点击任意空白处继续', '点击空白处关闭',
                     '點擊空白處繼續', '點擊任意空白處關閉',
                     'Click anywhere to continue', 'Tap anywhere to continue',
                     'Tap blank area to close', 'Click to Continue'):
            with self.subTest(text=text):
                self.assertRegex(text, CONTINUE_PROMPT_PATTERN)
        for text in ('获得', 'x90', '登录', '点击连接'):
            with self.subTest(text=text):
                self.assertNotRegex(text, CONTINUE_PROMPT_PATTERN)


if __name__ == "__main__":
    unittest.main()
