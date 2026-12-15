import json
import unittest
from unittest.mock import Mock, patch

import numpy as np

from scripts.mumu_notice_probe import PACKAGE, Task, on_start_screen, scroll_position
from scripts.mumu_probe import sample_frames
from src.mumu import MuMuDeviceManager, instance_info


class TestMuMuProbe(unittest.TestCase):
    def setUp(self):
        self.info = dict(error_code=0, index='3', adb_host_ip='127.0.0.1', adb_port=16480,
                         is_android_started=True, pid=1234, android_version='15.0')

    @patch('src.mumu.subprocess.run')
    def test_only_selected_running_local_instance_is_accepted(self, run):
        run.return_value.stdout = json.dumps(self.info).encode()
        self.assertEqual(instance_info('MuMuManager.exe', 3), self.info)
        self.assertEqual(run.call_args.args[0][-2:], ['-v', '3'])
        for field, value in [('index', '0'), ('error_code', 1), ('is_android_started', False),
                             ('adb_host_ip', '0.0.0.0'), ('adb_port', 0)]:
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                run.return_value.stdout = json.dumps({**self.info, field: value}).encode()
                instance_info('MuMuManager.exe', 3)

    @patch('src.mumu.instance_info')
    def test_restarted_instance_or_changed_app_stops_probe(self, info):
        manager = MuMuDeviceManager.__new__(MuMuDeviceManager)
        manager.instance = self.info
        manager.manager = 'MuMuManager.exe'
        manager.index = 3
        manager.bound_device = Mock()
        info.return_value = dict(self.info, pid=5678)
        with self.assertRaisesRegex(RuntimeError, 'instance changed'):
            manager.verify_target(PACKAGE)
        manager.device.app_current.assert_not_called()
        info.return_value = self.info
        manager.device.shell.return_value = ''
        manager.device.app_current.return_value.package = 'app.lawnchair'
        with self.assertRaisesRegex(RuntimeError, 'app.lawnchair'):
            manager.verify_target(PACKAGE)

    @patch('src.mumu.instance_info')
    def test_display_focus_avoids_activity_dump_and_rejects_ambiguous_focus(self, info):
        manager = MuMuDeviceManager.__new__(MuMuDeviceManager)
        manager.instance = info.return_value = self.info
        manager.manager = 'MuMuManager.exe'
        manager.index = 3
        manager.bound_device = Mock()
        focus = '  mCurrentFocus=Window{51fbccb u0 com.kuro.cloudgame/.GameActivity}'
        manager.device.shell.return_value = focus
        self.assertEqual(manager.verify_target('com.kuro.cloudgame'), 'com.kuro.cloudgame')
        for output in ('mCurrentFocus=null', focus + '\n' + focus, focus.replace('cloudgame', 'other')):
            manager.device.shell.return_value = output
            with self.assertRaises(RuntimeError):
                manager.verify_target('com.kuro.cloudgame')
        manager.device.app_current.assert_not_called()

    def test_frame_statistics_distinguish_static_content_from_capture_failures(self):
        capture = Mock()
        frame = np.full((72, 128, 3), 75, np.uint8)
        capture.get_frame.side_effect = [None, np.zeros_like(frame), frame, frame.copy(), frame + 1]
        last, stats = sample_frames(capture, 5)
        np.testing.assert_array_equal(last, frame + 1)
        self.assertEqual(stats['size'], [128, 72])
        self.assertEqual(stats['valid'], 3)
        self.assertEqual(stats['black'], 1)
        self.assertEqual(stats['missing'], 1)
        self.assertEqual(stats['repeated'], 1)

    @patch('ok.core.events.communicate.adb_devices.emit')
    def test_refresh_reports_disconnect_and_recovery_without_rediscovery(self, emit):
        manager = MuMuDeviceManager.__new__(MuMuDeviceManager)
        manager.config = {'preferred': 'MuMu-3', 'capture': 'ipc'}
        device = {'connected': True}
        manager.device_dict = {'MuMu-3': device}
        manager.verify_target = Mock(side_effect=[RuntimeError('disconnected'), 'com.kuro.cloudgame'])
        with self.assertRaisesRegex(RuntimeError, 'disconnected'):
            manager.do_refresh()
        self.assertFalse(device['connected'])
        emit.assert_called_once_with(True)
        manager.do_refresh(current=True)
        self.assertTrue(device['connected'])
        self.assertEqual(emit.call_count, 2)
        self.assertEqual(manager.config, {'preferred': 'MuMu-3', 'capture': 'ipc'})

    def test_reject_black_screen_and_rotation(self):
        capture = Mock()
        capture.get_frame.return_value = np.zeros((72, 128, 3), np.uint8)
        with self.assertRaisesRegex(RuntimeError, 'No usable'):
            sample_frames(capture, 2)
        frame = np.full((72, 128, 3), 75, np.uint8)
        capture.get_frame.side_effect = [frame, np.rot90(frame)]
        with self.assertRaisesRegex(RuntimeError, 'orientation'):
            sample_frames(capture, 2)

    def test_changing_banner_does_not_count_as_scrolling(self):
        gray = np.full((720, 1280), 240, np.uint8)
        gray[109:141, 1045:1055] = 80
        gray[184:299, 1046:1053] = 0
        self.assertFalse(on_start_screen(gray))
        self.assertEqual(scroll_position(gray), 0)
        gray[200:550, 350:980] = 42
        self.assertEqual(scroll_position(gray), 0)
        gray[184:299, 1046:1053] = 240
        gray[282:397, 1046:1053] = 0
        self.assertEqual(scroll_position(gray), 98)
        gray[111:141, 395:543] = 30
        self.assertIsNone(scroll_position(gray))

    def test_unknown_screen_never_receives_input(self):
        task = Task.__new__(Task)
        task.observe = Mock(return_value=np.zeros((720, 1280), np.uint8))
        task.back = Mock()
        task.click = Mock()
        task.reset_to_start()
        self.assertFalse(task.verify_start_state())
        task.back.assert_not_called()
        task.click.assert_not_called()
