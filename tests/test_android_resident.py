from threading import Lock
from unittest.mock import Mock, patch

from ok import TaskDisabledException, TriggerTask

from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidAutoCombatTask import AndroidAutoCombatTask
from src.task.AndroidResidentCombatTask import AndroidResidentCombatTask
from tests.test_android_combat import AndroidCombatCase
from tests.test_android_daily import screenshot
from tests.test_android_daily_routine import VERINA_SETTINGS


class TestResidentCombat(AndroidCombatCase):
    task_class = AndroidResidentCombatTask

    def setUp(self):
        super().setUp()
        self.executor.lock = Lock()
        self.executor.paused = False
        self.executor.exclusive_owner = self.executor.current_job = None
        self.executor.current_task = self.task
        self.card = AndroidAutoCombatTask(self.executor, None)
        self.card.config = {**self.card.default_config, 'Practice one rotation': True, 'Recover at beacon': True}
        self.executor.onetime_tasks = [self.card]
        self.executor.onetime_task_queue = []
        self.executor.get_task_by_class = Mock(return_value=self.card)
        self.executor.remove_onetime_task = Mock()
        self.executor._wake_executor = Mock()
        self.executor.enqueue_onetime_task = Mock()
        self.executor.interaction = Mock()
        self.task._app = Mock()
        self.task._app.tr = lambda key: key
        self.task._app.start_controller.starting = False
        self.task.screenshot = Mock()
        self.task.notification = Mock()
        self.task.click_box = Mock()
        self.task.click = Mock()
        self.task.config = {'_enabled': True}
        self.task.on_create()
        self.assertIsInstance(self.task, TriggerTask)
        self.assertFalse(self.task.enabled)
        self.task.enable()
        # The original fixture masks the active HP bar. Replay a healthy one.
        self.world[672:694, 524:796] = screenshot('combat_verina_upper.png')[672:694, 524:796]
        self.enemy = self.with_boss(self.world)

    @staticmethod
    def with_boss(frame):
        frame = frame.copy()
        frame[35:61, 442:846] = screenshot('combat_boss.png')
        return frame

    def poll(self, *frames):
        self.task.next_frame.side_effect = frames
        self.assertFalse(self.task.run())
        self.assertFalse(self.task.engaged)
        self.assertIsNone(self.task._run_team)
        self.assertIsNone(self.task.last_frame)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_two_encounters_per_team_require_stable_clear_then_fresh_target(self, hold):
        for verina in (False, True):
            start = self.world
            switched = self.world.copy()
            switched[248:310, 1140:1210] = screenshot('combat_switched.png')[156:218, 1140:1210]
            if verina:
                self.card.config.update(VERINA_SETTINGS)
                start = screenshot('combat_verina_upper.png')
                switched = screenshot('combat_verina_ready.png')
            enemy = self.with_boss(start)
            end = switched.copy()
            end[380:470, :1000] = screenshot('combat_result.png')[380:470, :1000]
            self.down.reset_mock()
            self.up.reset_mock()
            for attempt in (1, 2):
                self.poll(*([enemy] * 5), switched, end, end)
                self.assertEqual(self.task.report['Combat result'], 'Victory')
                self.assertEqual(self.task.report['End reason'], 'Boss reward appeared')
                self.assertEqual(self.down.call_count, attempt)
                self.assertEqual(self.down.call_args.args[3:], (1173, 186 if verina else 278))
                self.assertEqual(self.up.call_count, attempt)
                self.poll(enemy)
                self.poll(start, enemy)
                self.poll(screenshot('terminal.png'))
                self.poll(enemy)
                self.assertTrue(self.task.wait_for_clear)
                self.poll(start, start)
                self.assertFalse(self.task.wait_for_clear)
            self.assertTrue(self.card.config['Practice one rotation'])
            self.assertTrue(self.card.config['Recover at beacon'])

    def test_idle_and_non_world_frames_never_touch_or_prepare(self):
        with patch.object(self.task, 'prepare_touch') as prepare:
            for name in ('terminal.png', 'daily.png', 'mail.png', 'world_pad.png', 'domain_result.png',
                         'domain_tacet_clock.png', 'combat_touch.png'):
                self.poll(screenshot(name))
            self.poll(self.enemy, self.world)
            self.poll(self.enemy, screenshot('world_pad.png'))
            self.assertTrue(self.task.enabled)
            prepare.assert_not_called()
        self.down.assert_not_called()
        self.task.click_box.assert_not_called()
        self.task.click.assert_not_called()

    def test_queue_arrives_on_final_frame_and_invalid_config_never_touches(self):
        def capture():
            if self.task.next_frame.call_count == 2:
                self.executor.onetime_task_queue.append(self.card)
            return self.enemy

        self.task.next_frame.side_effect = capture
        with patch.object(self.task, 'fight') as fight:
            self.task.run()
            self.executor.onetime_task_queue.clear()
            self.card.config['Team slot 2'] = 'hiyuki'
            self.poll()
            fight.assert_not_called()
        self.assertEqual(self.task.next_frame.call_count, 2)
        self.assertFalse(self.task.enabled)
        self.task.notification.assert_called_once()
        self.down.assert_not_called()

    def test_busy_before_or_during_sampling(self):
        with patch.object(self.task, 'fight') as fight:
            for obj, field, value in ((self.executor, 'current_task', self.card),
                                      (self.executor, 'onetime_task_queue', [self.card]),
                                      (self.card, '_enabled', True), (self.executor, 'paused', True),
                                      (self.executor, 'exclusive_owner', 'MCP'),
                                      (self.task._app.start_controller, 'starting', True)):
                with patch.object(obj, field, value):
                    self.poll()
                self.assertTrue(self.task.enabled)
            self.task.next_frame.assert_not_called()
            self.task.sleep.side_effect = lambda _: self.executor.onetime_task_queue.append(self.card)
            self.poll(self.enemy)
            self.executor.onetime_task_queue.clear()
            self.task.sleep.side_effect = None
            self.poll(self.enemy, self.world)
            fight.assert_not_called()
        self.down.assert_not_called()

    def test_exclusive_job_interrupts_idle_sample_without_disabling_trigger(self):
        with self.assertRaises(TaskDisabledException):
            self.poll(self.enemy, TaskDisabledException())
        self.assertTrue(self.task.enabled)
        self.poll(self.enemy, self.world)
        self.assertTrue(self.task.enabled)
        self.down.assert_not_called()

    def test_fault_disables_until_manual_restart(self):
        low = self.world.copy()
        low[672:694, 524:796] = screenshot('combat_active_low.png')
        for frame in (low, screenshot('unconscious.png'), screenshot('disconnected.png'),
                      screenshot('combat_verina_upper.png')):
            self.task.enable()
            self.poll(frame, frame)
            self.assertFalse(self.task.enabled)
            self.assertTrue(self.task.report['End reason'])
            self.poll(self.enemy, self.enemy)
        self.task.enable()
        self.manager.verify_target.side_effect = RuntimeError('focus lost')
        self.poll()
        self.assertFalse(self.task.enabled)
        self.assertEqual(self.task.report['End reason'], 'focus lost')
        self.down.assert_not_called()
        self.task.click_box.assert_not_called()

    def test_timeout_unknown_and_target_loss_do_not_reenter(self):
        for outcome in ('Timeout', 'Unknown', 'Disengaged', 'No encounter'):
            self.task.enable()
            with patch.object(self.task, 'fight', return_value=(outcome, 'stopped')) as fight:
                self.poll(self.enemy, self.enemy)
                self.poll(self.enemy, self.enemy)
                fight.assert_called_once()
                self.assertFalse(self.task.enabled)
                self.assertEqual(self.task.report['Combat result'], outcome)
        self.down.assert_not_called()

    def test_pause_disable_and_exception_release_held_contact(self):
        def interrupt(*args):
            if cause == 'pause':
                self.executor.blocked_by_pause.return_value = True
            elif cause == 'disable':
                self.task.disable()
                self.executor.check_enabled.side_effect = TaskDisabledException()
            else:
                raise RuntimeError('native failure')
            return 0

        self.down.side_effect = interrupt
        for cause in ('pause', 'disable', 'failure'):
            self.task.enable()
            self.executor.blocked_by_pause.return_value = False
            self.executor.check_enabled.side_effect = None
            self.down.reset_mock()
            self.up.reset_mock()
            if cause == 'disable':
                with self.assertRaises(TaskDisabledException):
                    self.poll(*([self.enemy] * 5))
            else:
                self.poll(*([self.enemy] * 5))
            self.assertFalse(self.task.enabled)
            self.down.assert_called_once()
            self.up.assert_called_once_with(42, 0, 1)
