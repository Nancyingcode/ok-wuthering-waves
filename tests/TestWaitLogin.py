import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok import Box, CannotFindException, find_boxes_by_name
from ok.core.events import communicate
from ok.task.TaskExecutor import TaskExecutor
from ok.task.exceptions import TaskDisabledException
from src.Labels import Labels
from src.task.BaseWWTask import BaseWWTask, LOGIN_CLICK_SETTLE_TIME, LOGIN_TEXTS, LOGIN_TIMEOUT


class TextBox:
    def __init__(self, name):
        self.name = name


class FakeLoginTask:
    """Drives BaseWWTask.wait_login with scripted OCR frames.

    Each entry in frames is the list of TextBox returned by one ocr() call,
    so a frame sequence like [[login], []] simulates a login button that
    disappears while the game's own auto login is running (#1356).
    """

    def __init__(self, frames):
        self.frames = list(frames)
        self.logged_in = False
        self.debug = False
        self.clicked = []
        self.slept = []
        self.start_device = Mock()
        self.back = Mock()
        self.executor = Mock()
        manager = self.executor.device_manager
        manager.get_preferred_device.return_value = {'device': 'windows'}
        manager.hwnd_window.hwnd = 42
        manager.hwnd_window.exists = True
        manager.hwnd_window.exe_full_path = 'E:/Game/Client-Win64-Shipping.exe'
        self.executor.method.hwnd_window = manager.hwnd_window

    def in_team_and_world(self):
        return False

    def handle_monthly_card(self):
        return False

    def find_one(self, *args, **kwargs):
        return None

    def box_of_screen(self, *args, **kwargs):
        return args

    def ocr(self, log=False):
        return self.frames.pop(0) if self.frames else []

    def find_boxes(self, texts, boundary=None, match=None):
        if not texts:
            return None
        if match == LOGIN_TEXTS:
            return [b for b in texts
                    if 'log' in b.name.lower() or '登录' in b.name or '登入' in b.name] or None
        if match == "+86":
            return [b for b in texts if '+86' in b.name] or None
        return find_boxes_by_name(texts, match) if match else None

    def click(self, target, after_sleep=0):
        self.clicked.append([b.name for b in target])
        return True

    def sleep(self, timeout):
        self.slept.append(timeout)

    def log_info(self, *args, **kwargs):
        pass

    def tr(self, message):
        return message

    def log_debug(self, *args, **kwargs):
        pass


class TestWaitLogin(unittest.TestCase):

    def timed_login(self, frames):
        # 保留 2.0.22 的真实等待和超时日志逻辑，用虚拟时钟模拟长时间更新。
        task = FakeLoginTask(frames)
        task.info_set = Mock()
        task.is_main = lambda esc: BaseWWTask.is_main(task, esc)
        task.wait_login = lambda: BaseWWTask.wait_login(task)
        task.in_realm = lambda: False
        task.in_team_and_world = lambda: not task.frames
        task.executor.exit_event.is_set.return_value = False
        task.executor.blocked_by_pause.return_value = False
        task.executor.wait_until_settle_time = 0
        task.executor.current_task.exit_after_task = True
        task.wait_until = lambda *args, **kwargs: TaskExecutor.wait_condition(task.executor, *args, **kwargs)
        self.now = 0

        def advance():
            self.now += 120

        task.executor.next_frame.side_effect = advance
        clock = Mock()
        clock.time.side_effect = clock.monotonic.side_effect = lambda: self.now
        self.enterContext(patch('ok.task.TaskExecutor.time', clock))
        self.enterContext(patch('src.task.BaseWWTask.time', clock))
        self.enterContext(patch('src.game_launcher.time', clock))
        return task

    def test_update_blocks_escape_and_login_even_after_settle(self):
        for text in ('正在下载：6.03M/12.01M', '正在下載', 'Verifying game files', '正在解压',
                     '正在编译着色器 3%', '正在編譯著色器', 'Compiling shaders'):
            with self.subTest(text=text):
                login = TextBox('Log In')
                progress = [TextBox(text), login]
                task = FakeLoginTask([[login], progress, progress])
                task.wait_login = lambda: BaseWWTask.wait_login(task)
                for _ in range(2):
                    self.assertFalse(BaseWWTask.is_main(task))
                    self.assertTrue(task.login_screen_visible)
                self.assertFalse(task.clicked)
                task.back.assert_not_called()

    @patch('src.task.BaseWWTask.wait_for_update_restart', return_value=True)
    def test_restart_requires_unique_confirm_and_runs_once_per_dialog(self, restart):
        dialog = TextBox('更新完成，游戏即将重启。')
        confirm = TextBox('确认')
        ready = [dialog, confirm, TextBox('正在下载：11.06G/11.06G')]
        task = FakeLoginTask([[dialog], [dialog, TextBox('确认登录')], [dialog, confirm, TextBox('OK')], ready, ready])
        for _ in range(3):
            self.assertFalse(BaseWWTask.wait_login(task))
            self.assertTrue(task.login_screen_visible)
            self.assertFalse(task.clicked)
            task.start_device.assert_not_called()
        for _ in range(2):
            self.assertFalse(BaseWWTask.wait_login(task))
        self.assertEqual(task.clicked, [['确认']])
        restart.assert_called_once()
        self.assertEqual(restart.call_args.args[1].hwnd, 42)
        task.start_device.assert_not_called()

    @patch('src.task.BaseWWTask.wait_for_update_restart')
    def test_failed_confirmation_does_not_start_device(self, restart):
        task = FakeLoginTask([[TextBox('The game will restart'), TextBox('Confirm')]])
        task.click = Mock(return_value=False)
        self.assertFalse(BaseWWTask.wait_login(task))
        task.click.assert_called_once()
        restart.assert_not_called()
        task.start_device.assert_not_called()

    def test_no_restart_click_without_a_verified_pc_window(self):
        for device in (None, {'device': 'adb'}, {'device': 'browser'},
                       {'device': 'windows', 'full_path': 'D:/Other/Client-Win64-Shipping.exe'}):
            with self.subTest(device=device):
                task = FakeLoginTask([[TextBox('游戏即将重启'), TextBox('确认')]])
                task.executor.device_manager.get_preferred_device.return_value = device
                self.assertFalse(BaseWWTask.wait_login(task))
                self.assertTrue(task.login_screen_visible)
                self.assertFalse(task.clicked)
                task.start_device.assert_not_called()

    def test_changed_window_during_settle_blocks_confirmation(self):
        task = FakeLoginTask([[TextBox('游戏即将重启'), TextBox('确认')]])
        task.sleep = lambda _: setattr(task.executor.device_manager.hwnd_window, 'hwnd', 73)
        with self.assertRaises(CannotFindException):
            BaseWWTask.wait_login(task)
        self.assertFalse(task.clicked)
        task.start_device.assert_not_called()

    def test_restart_consumes_only_remaining_update_budget(self):
        progress = [TextBox('正在校验')]
        dialog = [TextBox('游戏即将重启'), TextBox('确认')]
        task = self.timed_login([progress] * 58 + [dialog])

        def advance(seconds):
            self.now += seconds

        task.executor.exit_event.wait.side_effect = advance
        with self.assertRaisesRegex(CannotFindException, 'Timed out on the game login screen'):
            BaseWWTask.ensure_main(task)
        self.assertEqual(self.now, 2 * 60 * 60)
        self.assertEqual(task.clicked, [['确认']])
        task.start_device.assert_not_called()
        self.assertIsNone(task._update_deadline)
        task.executor.submit.assert_called_once_with(communicate.quit.emit, name='quit after login timeout')

    def test_long_update_then_login_without_timeout_log(self):
        progress = [TextBox('Downloading resources')]
        phone = [TextBox('登录'), TextBox('+86 手机号')]
        task = self.timed_login([progress] * 8 + [[TextBox('遊戲即將重啟'), TextBox('確認')]] + [phone] * 4)

        def restarted(seconds):
            self.now += seconds
            task.executor.device_manager.hwnd_window.hwnd = 72

        task.executor.exit_event.wait.side_effect = restarted
        task.executor.method.get_frame_for_probe.return_value = object()
        with patch('ok.task.TaskExecutor.logger') as logger:
            BaseWWTask.ensure_main(task)
        self.assertGreater(self.now, LOGIN_TIMEOUT)
        self.assertTrue(task.logged_in)
        self.assertEqual(task.clicked, [['確認']])
        task.executor.method.get_frame_for_probe.assert_called_once()
        task.start_device.assert_not_called()
        task.executor.submit.assert_not_called()
        self.assertNotIn('timeout', str(logger.info.call_args_list))

    def test_update_error_over_progress_and_restart_does_not_renew_login(self):
        progress = [TextBox('Downloading resources')]
        failed = [*progress, TextBox('Download failed'), TextBox('The game will restart'), TextBox('OK')]
        task = self.timed_login([progress] + [failed] * 10)
        with self.assertRaises(CannotFindException):
            BaseWWTask.ensure_main(task)
        self.assertTrue(task.frames)
        self.assertFalse(task.clicked)
        task.start_device.assert_not_called()
        task.back.assert_not_called()
        task.executor.submit.assert_called_once_with(communicate.quit.emit, name='quit after login timeout')

    def test_stuck_update_stops_after_two_hours(self):
        task = self.timed_login([[TextBox('正在校验')]] * 65)
        with self.assertRaisesRegex(CannotFindException, 'Timed out on the game login screen'):
            BaseWWTask.ensure_main(task)
        self.assertEqual(self.now, 2 * 60 * 60)
        task.executor.submit.assert_called_once_with(communicate.quit.emit, name='quit after login timeout')

    def test_network_error_does_not_renew_download_or_click_login(self):
        failed = [TextBox('正在下載'), TextBox('網路連接異常'), TextBox('登入')]
        task = self.timed_login([failed] * 10)
        with self.assertRaises(CannotFindException):
            BaseWWTask.ensure_main(task)
        self.assertTrue(task.frames)
        self.assertFalse(task.clicked)
        task.back.assert_not_called()

    def test_stale_update_does_not_extend_ordinary_login(self):
        phone = [TextBox('登录'), TextBox('+86 手机号')]
        task = self.timed_login([[TextBox('正在下载')]] + [phone] * 10)
        with self.assertRaises(CannotFindException):
            BaseWWTask.ensure_main(task)
        self.assertLessEqual(self.now, LOGIN_TIMEOUT + 2 * 120)
        self.assertFalse(task.clicked)

    def test_update_wait_remains_cancellable(self):
        task = self.timed_login([[TextBox('正在下载')]] * 3)
        task.executor.next_frame.side_effect = [None, TaskDisabledException()]
        with self.assertRaises(TaskDisabledException):
            BaseWWTask.ensure_main(task)
        task.executor.submit.assert_not_called()
        self.assertFalse(task.clicked)

    def test_transient_login_button_is_not_clicked(self):
        # Global server auto login: the login button disappears by itself,
        # clicking it would pop up the account/password dialog (#1356).
        task = FakeLoginTask(frames=[[TextBox('Log In')], []])

        result = BaseWWTask.wait_login(task)

        self.assertFalse(result)
        self.assertEqual(task.clicked, [])
        self.assertEqual(task.slept, [LOGIN_CLICK_SETTLE_TIME])
        self.assertFalse(task.login_screen_visible)

    def test_persistent_login_button_is_clicked(self):
        # No saved credentials: the login button stays, so it must be clicked.
        task = FakeLoginTask(frames=[[TextBox('Log In')], [TextBox('Log In')]])

        result = BaseWWTask.wait_login(task)

        self.assertFalse(result)
        self.assertEqual(task.clicked, [['Log In']])
        self.assertTrue(task.login_screen_visible)

    def test_no_click_and_no_settle_when_phone_login_is_already_shown(self):
        # +86 phone login present on the first frame: the pre-existing guard
        # must skip both the click and the settle wait entirely.
        task = FakeLoginTask(frames=[[TextBox('登录'), TextBox('+86 手机号')]])

        result = BaseWWTask.wait_login(task)

        self.assertFalse(result)
        self.assertEqual(task.clicked, [])
        self.assertEqual(task.slept, [])
        self.assertTrue(task.login_screen_visible)

    def test_no_click_when_phone_login_appears_after_settle(self):
        # CN phone-number login screen (+86) must never be auto clicked,
        # even when it only shows up on the confirmation frame.
        task = FakeLoginTask(frames=[[TextBox('登录')],
                                     [TextBox('登录'), TextBox('+86 手机号')]])

        result = BaseWWTask.wait_login(task)

        self.assertFalse(result)
        self.assertEqual(task.clicked, [])

    def switch_screen(self, text, top=950):
        # Synthetic OCR at 1920x1080. Keep the real team checks, region filtering and text matching.
        task = FakeLoginTask(frames=[[Box(880, top, 160, 32, name=text)]])
        task.in_team = lambda: BaseWWTask.in_team(task)
        task.in_team_and_world = lambda: BaseWWTask.in_team_and_world(task)
        task.find_one = lambda label, **kwargs: True if label == Labels.switch_account else None
        task.executor = SimpleNamespace(method=SimpleNamespace(width=1920, height=1080))
        task.out_of_ratio = lambda: False
        task.get_box_by_name = lambda name: Box(1400, 780, 520, 300, name=name)
        task.box_of_screen = BaseWWTask.box_of_screen.__get__(task)
        task.find_boxes = BaseWWTask.find_boxes.__get__(task)
        task.wait_login = lambda: BaseWWTask.wait_login(task)
        task.click_relative = Mock()
        task.back = Mock()
        return task

    def test_switch_account_needs_a_lower_connect_prompt(self):
        for text, top in [('side ui', 950), ('點擊連線', 110), ('点击联线', 110)]:
            with self.subTest(text=text, top=top):
                task = self.switch_screen(text, top)
                self.assertFalse(task.wait_login())
                task.click_relative.assert_not_called()
                self.assertFalse(task.login_screen_visible)
                self.assertFalse(task.logged_in)

    def test_simplified_connect_prompt_still_requires_account_icon(self):
        task = self.switch_screen('点击联线')
        task.find_one = lambda *args, **kwargs: None
        self.assertFalse(task.wait_login())
        task.click_relative.assert_not_called()
        self.assertFalse(task.login_screen_visible)

    def test_connect_screen_retries_without_pressing_escape(self):
        # OpenCC 在个人版中是可选依赖，直接覆盖 OCR 简化前后的文本。
        for prompt in ('点击连接', '點撃連線', '點擊連線', '點擊連接', '点击联线', '点击联接', 'Click to Connect'):
            with self.subTest(prompt=prompt):
                task = self.switch_screen(prompt)
                self.assertFalse(BaseWWTask.is_main(task))
                self.assertTrue(task.login_screen_visible)
                task.click_relative.assert_called_once_with(0.503, 0.926, hcenter=True, vcenter=True, after_sleep=3)
                task.back.assert_not_called()

    def test_login_timeout_only_queues_exit_for_exit_after_task(self):
        for exit_after in (True, False, None):
            with self.subTest(exit_after=exit_after):
                executor = Mock()
                executor.current_task = None if exit_after is None else SimpleNamespace(exit_after_task=exit_after)
                task = SimpleNamespace(tr=str, info_set=Mock(), executor=executor, logged_in=False)

                def wait_for_world(*args, **kwargs):
                    task.login_screen_visible = True
                    return False

                task.wait_until = Mock(side_effect=wait_for_world)
                with self.assertRaisesRegex(CannotFindException, 'Timed out on the game login screen'):
                    BaseWWTask.ensure_main(task)

                if exit_after:
                    task.executor.submit.assert_called_once_with(communicate.quit.emit, name='quit after login timeout')
                else:
                    task.executor.submit.assert_not_called()

    def test_world_timeout_after_login_does_not_queue_exit(self):
        task = SimpleNamespace(tr=str, info_set=Mock(), executor=Mock(), logged_in=True,
                               login_screen_visible=True, wait_until=Mock(return_value=False))
        task.executor.current_task.exit_after_task = True

        with self.assertRaisesRegex(Exception, 'Please start in game world and in team'):
            BaseWWTask.ensure_main(task)

        self.assertFalse(task.login_screen_visible)
        task.executor.submit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
