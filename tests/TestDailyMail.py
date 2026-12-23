import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call

import numpy as np

from ok import Box, TaskDisabledException
from src.task.DailyTask import DailyTask


class TestDailyMail(unittest.TestCase):
    def setUp(self):
        task = self.task = DailyTask.__new__(DailyTask)
        self.terminal = np.zeros((1080, 1920, 3), dtype=np.uint8)
        self.mail = np.zeros_like(self.terminal)
        task._executor = SimpleNamespace(frame=self.terminal, check_enabled=Mock(),
                                         method=SimpleNamespace(width=1920, height=1080),
                                         device_manager=SimpleNamespace(supported_ratio=16 / 9))
        for name in ('info_set', 'back', 'click', 'ensure_main', 'log_warning', 'draw_boxes', 'ocr'):
            setattr(task, name, Mock())
        task.click.side_effect = self.open_mail
        self.button = Box(226, 979, 76, 24, name='全部领取')
        task.ocr.return_value = [self.button]
        self.mail[980:1002, 130:170] = 255
        self.terminal[1036:1053, 1078:1123] = 255
        # 旧入口上的时钟仅有白色轮廓。
        self.terminal[1046:1049, 1208:1250] = 255

    def open_mail(self, *args, **kwargs):
        self.task.executor.frame = self.mail

    def test_new_terminal_avoids_clock_and_clicks_ocr_box(self):
        self.task.claim_mail()
        self.assertEqual(self.task.click.call_args_list, [
            call(0.573, 0.958, after_sleep=1.2), call(self.button, after_sleep=1.5)])
        self.task.ensure_main.assert_called_once_with(time_out=20)
        self.task.log_warning.assert_not_called()

    def test_legacy_terminal_and_localized_claim_labels(self):
        self.terminal.fill(0)
        self.terminal[1036:1053, 1208:1250] = 255
        for label in ('一鍵領取', 'Claim All', 'Collect All', '一括受取', 'すべて受け取る', '모두 받기', 'Reclamar todo'):
            with self.subTest(label=label):
                self.task.executor.frame = self.terminal
                self.task.click.reset_mock()
                self.button.name = label
                self.task.claim_mail()
                self.assertEqual(self.task.click.call_args_list, [
                    call(0.64, 0.958, after_sleep=1.2), call(self.button, after_sleep=1.5)])

    def test_missing_or_ambiguous_envelope_skips_all_clicks(self):
        self.terminal.fill(0)
        self.task.claim_mail()
        self.terminal[1036:1053, 1078:1250] = 255
        self.task.claim_mail()
        self.task.ocr.assert_not_called()
        self.task.click.assert_not_called()
        self.assertEqual(self.task.ensure_main.call_count, 2)
        self.task.log_warning.assert_not_called()

    def test_missing_duplicate_delete_partial_and_misplaced_labels_never_claim(self):
        button = self.button
        for boxes in ([], [button, button], [Box(226, 979, 76, 24, name='删除已读')],
                      [Box(226, 979, 76, 24, name='全部领取奖励')], [Box(226, 979, 76, 24, name='Claim')],
                      [Box(445, 979, 76, 24, name='Claim All')]):
            with self.subTest(boxes=boxes):
                self.task.executor.frame = self.terminal
                self.task.click.reset_mock()
                self.task.ensure_main.reset_mock()
                self.task.ocr.return_value = boxes
                self.task.claim_mail()
                self.task.click.assert_called_once_with(0.573, 0.958, after_sleep=1.2)
                self.task.ensure_main.assert_called_once()
                self.task.log_warning.assert_not_called()

    def test_dim_claim_button_skips_even_with_exact_label(self):
        self.mail[980:1002, 130:170] = 180
        self.task.claim_mail()
        self.task.click.assert_called_once_with(0.573, 0.958, after_sleep=1.2)
        self.task.ensure_main.assert_called_once()
        self.task.log_warning.assert_not_called()

    def test_ocr_error_recovers_without_fallback_click(self):
        self.task.ocr.side_effect = RuntimeError('OCR unavailable')
        self.task.claim_mail()
        self.task.log_warning.assert_called_once()
        self.task.click.assert_called_once_with(0.573, 0.958, after_sleep=1.2)
        self.task.ensure_main.assert_called_once()

    def test_cancellation_during_ocr_blocks_a_recognized_claim(self):
        def read_button(**kwargs):
            self.task.executor.check_enabled.side_effect = TaskDisabledException()
            return [self.button]

        self.task.ocr.side_effect = read_button
        with self.assertRaises(TaskDisabledException):
            self.task.claim_mail()
        self.task.click.assert_called_once_with(0.573, 0.958, after_sleep=1.2)
        self.task.ensure_main.assert_not_called()

    def test_cancellation_stops_input_without_recovery(self):
        self.task.ocr.side_effect = TaskDisabledException()
        with self.assertRaises(TaskDisabledException):
            self.task.claim_mail()
        self.task.click.assert_called_once_with(0.573, 0.958, after_sleep=1.2)
        self.task.ensure_main.assert_not_called()
        self.task.log_warning.assert_not_called()
