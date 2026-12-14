import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np
from ok import Box
from ok.feature.FeatureSet import FeatureSet
from onnxocr.onnx_paddleocr import ONNXPaddleOcr

from main_android import android_config
from scripts.mumu_daily import daily_config
from src.task.AndroidDailyTask import AndroidDailyClaimTask, AndroidDailyTask, CHESTS, read_number

ROOT = Path(__file__).resolve().parents[1]


def screenshot(name):
    path = ROOT / 'ok_templates/android' / name
    if not path.exists():
        path = ROOT / 'tests/images/android' / name
    frame = cv2.imread(str(path))
    if frame is None:
        raise FileNotFoundError(path)
    return frame


class TestAndroidDaily(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = daily_config()
        cls.features = FeatureSet(False, None, 0.002, 0.002, **config['template_matching'])
        cls.ocr = ONNXPaddleOcr(use_angle_cls=False, **config['ocr']['params'])

    def setUp(self):
        self.task = self.make_task(AndroidDailyTask)

    def make_task(self, task_class):
        executor = SimpleNamespace(
            feature_set=self.features, device_manager=Mock(), scene=None, debug=False,
            config={'ocr': {'default': daily_config()['ocr']}, 'client': daily_config()['client']},
            ocr_lib=lambda _: self.ocr,
            blocked_by_pause=lambda: False, ocr_po_translation=None, text_fix={},
        )
        task = task_class(executor, None)
        task.click_box = Mock()
        task.next_frame = Mock()
        return task

    def test_android_qt_registration_is_isolated(self):
        config = android_config(Path(__file__))
        self.assertEqual(config['gui'], {'type': 'qt'})
        self.assertEqual((config['index'], config['client'], config['backend']), (3, 'cloud', 'ipc'))
        self.assertFalse(config['mcp']['enabled'])
        self.assertNotIn('windows', config)
        self.assertFalse(config.get('trigger_tasks'))
        self.assertEqual(config['onetime_tasks'], [[cls.__module__, cls.__name__]
                                                   for cls in (AndroidDailyTask, AndroidDailyClaimTask)])
        self.assertEqual(len(daily_config()['onetime_tasks']), 1)
        claim = self.make_task(AndroidDailyClaimTask)
        self.assertNotEqual(self.task.name, claim.name)
        self.assertTrue(claim.claim_rewards)
        self.assertFalse(self.task.claim_rewards)

    def test_failed_restart_clears_previous_result(self):
        self.task.report = {'activity': 110}
        self.task.info['Daily activity'] = 110
        self.task.executor.device_manager.verify_target.side_effect = RuntimeError('package changed')
        with self.assertRaisesRegex(RuntimeError, 'package changed'):
            self.task.run()
        self.assertIsNone(self.task.report)
        self.assertEqual(self.task.info, {})
        self.task.click_box.assert_not_called()

    def test_navigation_screens(self):
        for name in ('world', 'terminal', 'daily', 'weekly', 'reward'):
            with self.subTest(name=name):
                frame = screenshot(name + '.png')
                self.assertEqual(self.task.page(frame), name)
                self.assertIsNone(self.task.page(frame // 2))
        self.assertIsNone(self.task.page(np.zeros_like(frame)))
        with self.assertRaises(RuntimeError):
            self.task.page(frame[:, :1000])

    def test_disconnect_modal_blocks_input_even_though_button_matches(self):
        frame = screenshot('disconnected.png')
        self.assertIsNotNone(self.task.find_one('daily_claim', frame=frame))
        self.assertIsNone(self.task.page(frame))
        self.task.next_frame.return_value = frame
        with self.assertRaises(RuntimeError):
            self.task.return_to_world()
        self.task.click_box.assert_not_called()

    def test_real_zero_and_unearned_chests(self):
        frame = screenshot('daily.png')
        progress = self.task.progress(frame)
        self.assertEqual(progress, dict(activity=0, waveplates=0, task_claimable=True,
                                        chests={level: 'locked' for level in CHESTS}))
        frame[600:635, 243:332] = 0
        self.assertIsNone(self.task.activity(frame))

    def test_read_error_is_not_zero(self):
        for texts in ([], ['0/1'], ['180'], ['181/180'], ['1/180', '10/180']):
            boxes = [Box(0, 0, 1, 1, name=text) for text in texts]
            self.assertIsNone(read_number(boxes, r'([0-9]{1,3})/180', 180))

    def test_foreground_changed_before_navigation(self):
        manager = self.task.executor.device_manager
        manager.verify_target.side_effect = RuntimeError('package changed')
        with self.assertRaisesRegex(RuntimeError, 'package changed'):
            self.task.navigate('world', 'world_guide', 'daily')
        manager.verify_target.assert_called_once_with('com.kuro.cloudgame')
        self.task.click_box.assert_not_called()

    def test_native_client_is_explicit(self):
        self.task.executor.config.update(daily_config('native'))
        self.task.verify_target()
        self.task.executor.device_manager.verify_target.assert_called_once_with('com.kurogame.mingchao')

    def test_weekly_tab_must_switch_before_query(self):
        self.task.next_frame.return_value = screenshot('weekly.png')
        with patch.object(self.task, 'wait_page', side_effect=['weekly', 'daily']):
            self.task.open_daily()
        self.assertEqual(self.task.click_box.call_args.args[0].name, 'daily_inactive')

    def test_cloud_full_progress_and_scrolled_waveplates(self):
        world = screenshot('cloud_world.png')
        top = screenshot('cloud_daily.png')
        bottom = screenshot('cloud_scrolled.png')
        self.assertEqual(self.task.page(world), 'world')
        self.assertLess(self.task.scroll_thumb(top)[0], 5)
        self.assertGreater(self.task.scroll_thumb(bottom)[1], 434)
        self.task = self.make_task(AndroidDailyClaimTask)
        self.task.next_frame.side_effect = [top, top, bottom, bottom, world]
        self.task.swipe = Mock()
        self.task.executor.frame = bottom
        self.task.executor.wait_condition = lambda check, *args, **kwargs: check()
        with patch.object(self.task, 'wait_page', side_effect=['daily', 'world']):
            progress = self.task.run()
        self.assertEqual(progress['activity'], 110)
        self.assertEqual(progress['waveplates'], 180)
        self.assertEqual(progress['chests'], {level: 'claimed' for level in CHESTS})
        self.assertEqual(progress['collected'], [])
        self.assertEqual(self.task.info['Waveplates used'], '180/180')
        self.assertEqual(self.task.info['Chests collected this run'], '—')
        self.task.swipe.assert_called_once()
        self.task.click_box.assert_called_once()
        self.assertEqual(self.task.click_box.call_args.args[0].name, 'guide_close')

    def test_default_query_leaves_points_and_chest_untouched(self):
        for image in ('daily.png', 'earned.png'):
            with self.subTest(image=image):
                self.task.click_box.reset_mock()
                frame = screenshot(image)
                self.task.next_frame.side_effect = [frame, frame, screenshot('world.png')]
                with patch.object(self.task, 'wait_page', side_effect=['daily', 'world']):
                    progress = self.task.run()
                self.assertEqual(progress['collected'], [])
                self.task.click_box.assert_called_once()
                self.assertEqual(self.task.click_box.call_args.args[0].name, 'guide_close')

    def test_collect_points_and_chest_once_then_skip(self):
        daily = screenshot('daily.png')
        earned = screenshot('earned.png')
        claimed = screenshot('claimed.png')
        reward = screenshot('reward.png')
        self.task = self.make_task(AndroidDailyClaimTask)
        self.task.executor.frame = earned
        self.task.executor.wait_condition = lambda check, *args, **kwargs: check()
        self.task.next_frame.side_effect = [daily, daily, earned, earned, reward, claimed, claimed,
                                            screenshot('world.png')]
        with patch.object(self.task, 'wait_page', side_effect=['daily', 'reward', 'daily', 'world']):
            report = self.task.run()
        self.assertEqual(report['initial_activity'], 0)
        self.assertEqual(report['activity'], 20)
        self.assertEqual(report['collected'], [20])
        self.assertEqual(self.task.info['Daily activity'], '0 → 20')
        self.assertEqual(self.task.info['Chests collected this run'], [20])
        self.assertEqual([call.args[0].name for call in self.task.click_box.call_args_list],
                         ['daily_claim', 'chest_ready', 'reward_continue', 'guide_close'])
        self.task.click_box.reset_mock()
        self.task.collect(report)
        self.task.click_box.assert_not_called()

    def test_missing_or_contradictory_progress_blocks_rewards(self):
        progress = self.task.progress(screenshot('earned.png'))
        for points in (None, 0, 100):
            self.task.collect(dict(progress, activity=points))
        self.task.collect(dict(progress, chests={**progress['chests'], 20: 'unknown'}))
        self.task.click_box.assert_not_called()

    def test_ambiguous_point_settlement_never_retries(self):
        frame = screenshot('daily.png')
        self.task.next_frame.return_value = frame
        self.task.executor.wait_condition = Mock(return_value=None)
        with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
            self.task.collect(self.task.progress(frame))
        self.task.click_box.assert_called_once()

    def test_unconfirmed_chest_stops_after_one_tap(self):
        earned = screenshot('earned.png')
        self.task.next_frame.side_effect = [earned, screenshot('reward.png'), earned]
        with patch.object(self.task, 'wait_page', side_effect=['reward', 'daily']):
            with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
                self.task.collect(self.task.progress(earned))
        self.assertEqual([call.args[0].name for call in self.task.click_box.call_args_list],
                         ['chest_ready', 'reward_continue'])

    def test_covered_scrollbar_prevents_blind_swipes(self):
        frame = screenshot('cloud_daily.png')
        frame[:, 1246:1250] = 0
        self.task.next_frame.return_value = frame
        self.task.swipe = Mock()
        with self.assertRaisesRegex(RuntimeError, 'top'):
            self.task.first_page()
        self.task.swipe.assert_not_called()

    def test_no_waveplate_value_after_stalled_scroll(self):
        self.task.next_frame.return_value = screenshot('cloud_daily.png')
        self.task.executor.wait_condition = Mock(return_value=None)
        self.task.swipe = Mock()
        self.assertIsNone(self.task.find_waveplates())
        self.task.swipe.assert_called_once()

    def test_terminal_fallback_and_return(self):
        world = screenshot('world.png')
        world[25:65, 915:953] = 0
        terminal = screenshot('terminal.png')
        self.task.next_frame.side_effect = [world, world, terminal, screenshot('daily.png'), terminal, world]
        with patch.object(self.task, 'wait_page', side_effect=['world', 'terminal', 'daily', 'terminal', 'world']):
            self.task.open_daily()
            self.task.return_to_world()
        self.assertEqual([call.args[0].name for call in self.task.click_box.call_args_list],
                         ['world_terminal', 'terminal_guide', 'guide_close', 'terminal_close'])
