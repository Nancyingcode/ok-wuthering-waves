import os
import tempfile
import unittest
from concurrent.futures import Future
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QDateTime, QEvent
from PySide6.QtWidgets import QApplication, QStackedWidget, QVBoxLayout, QWidget

from ok import Config
from ok.core.task_manager import TaskManager
from ok.util.handler import ExitEvent
from src.globals import Globals
from src.gui.PlatformSwitch import connect_mumu
from src.mumu import ANDROID_TASKS, MuMuDeviceManager
from src.task.AndroidDailyRoutineTask import AndroidDailyRoutineTask
from src.task.AndroidDailyTask import AndroidDailyClaimTask
from src.task.AndroidDomainTask import AndroidDomainTask
from src.task.AndroidFarmEchoTask import AndroidFarmEchoTask
from src.task.AndroidResidentCombatTask import AndroidResidentCombatTask
from src.task.AndroidRewardTask import AndroidMailTask, AndroidRadioTask
from tests.test_android_daily import screenshot
from tests.test_android_daily_routine import VERINA_SETTINGS, VERINA_TEAM, progress


class TestPlatformSwitch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(Config, 'config_folder', self.folder))
        self.error = self.enterContext(patch('src.gui.PlatformSwitch.InfoBar.error'))
        self.events = self.enterContext(patch('src.gui.PlatformSwitch.communicate'))
        self.og = self.enterContext(patch('src.gui.PlatformSwitch.og'))
        self.og.exit_event = ExitEvent()
        self.addCleanup(self.og.exit_event.set)
        self.og.app.tr = lambda key: key
        self.og.app.start_controller.starting = False
        self.pc = Mock(handler=SimpleNamespace(executing=None, task_queue=[]))
        self.og.device_manager = self.pc
        self.tasks = [Mock(enabled=False)]
        self.triggers = [Mock(enabled=True)]
        self.features = object()
        self.executor = self.og.executor
        self.executor.configure_mock(paused=True, current_task=None, exclusive_owner=None, current_job=None,
                                     lock=Lock(), onetime_task_queue=[],
                                     onetime_tasks=self.tasks, trigger_tasks=self.triggers, feature_set=self.features,
                                     device_manager=self.pc, scene=None, debug=False, config={})
        self.future = Future()
        self.executor.submit.return_value.future = self.future
        manager = TaskManager.__new__(TaskManager)
        manager.task_executor = self.executor
        manager.scene = None
        manager.app = self.og.app
        self.og.task_manager = manager
        self.window = QWidget()
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.window.deleteLater)
        self.window.start_tab = QWidget(self.window)
        self.window.start_tab.vBoxLayout = QVBoxLayout(self.window.start_tab)
        self.window.start_tab.start_card = Mock()
        self.window.stackedWidget = QStackedWidget(self.window)
        self.window.onetime_tab = Mock()
        self.window.setting_tab = Mock()
        self.window.about_tab = Mock()
        self.window.navigationInterface = Mock()
        self.pc_page = QWidget()
        self.window.stackedWidget.addWidget(self.pc_page)
        self.globals = Globals(self.og.exit_event)
        self.globals.on_show_main_window(self.window)
        self.switch = self.globals.platform_switch

    def test_round_trip_restores_pc_and_preserves_instance_settings(self):
        from src.gui.CharacterCodeTab import CharacterCodeTab

        code_page = CharacterCodeTab()
        self.window.stackedWidget.addWidget(code_page)
        self.switch.index.setValue(4)
        self.switch.mode.setCurrentIndex(1)
        self.assertFalse(self.switch.isEnabled())
        self.assertEqual(self.switch.mode.currentIndex(), 0)
        self.assertIs(self.og.device_manager, self.pc)
        info = dict(pid=123, adb_port=16480, android_version='15.0')
        with patch('src.mumu.instance_info', return_value=info), patch('adbutils.AdbClient') as client, \
                patch.object(MuMuDeviceManager, 'get_resolution', return_value=(1280, 720)):
            client.return_value.device.return_value.get_state.return_value = 'device'
            android = connect_mumu(__file__, 4)
            self.addCleanup(android.close)
        self.future.set_result(android)
        self.assertEqual(self.switch.mode.currentIndex(), 1)
        self.assertFalse(self.pc_page.isEnabled())
        self.assertTrue(code_page.isEnabled())
        self.assertIs(self.executor.device_manager, android)
        self.assertIs(self.og.ok.device_manager, android)
        self.assertEqual(android.get_preferred_capture(), 'ipc')
        self.assertEqual([type(task) for task in self.executor.onetime_tasks], list(ANDROID_TASKS))
        trigger, = self.executor.trigger_tasks
        self.assertIsInstance(trigger, AndroidResidentCombatTask)
        self.assertFalse(trigger.enabled)
        self.assertFalse(self.switch.resident.isHidden())
        self.executor.get_task_by_class.return_value = trigger
        self.switch.resident.click()
        self.assertTrue(trigger.enabled)
        self.switch.pause_resident(True)
        self.assertFalse(trigger.enabled)
        self.assertFalse(self.switch.resident.isChecked())
        with patch.object(trigger, 'running', True):
            self.switch.resident.click()
            self.assertFalse(trigger.enabled)
            self.assertFalse(self.switch.resident.isChecked())
        self.switch.resident.click()
        self.assertIsNot(self.executor.feature_set, self.features)
        routine = self.executor.onetime_tasks[-1]
        self.assertIsInstance(routine, AndroidDailyRoutineTask)
        self.assertEqual(routine.config['Waveplate budget'], 0)
        self.assertFalse(self.switch.schedule.isHidden())
        self.switch.schedule.setChecked(True)
        self.assertTrue(self.switch.timer.isActive())
        combat = self.executor.onetime_tasks[5]
        combat.config['Practice one rotation'] = True
        folder = Path(self.folder) / 'android/mumu-4/configs'
        self.assertEqual(Path(combat.config.config_file).parent, folder)
        self.assertEqual(Path(android.config.config_file).parent, folder)
        with patch.object(android, 'verify_target') as verify:
            combat.verify_target()
            verify.assert_called_once_with('com.kuro.cloudgame')

        self.switch.mode.setCurrentIndex(0)
        self.assertFalse(self.switch.timer.isActive())
        self.assertTrue(self.switch.schedule.isHidden())
        self.assertTrue(self.switch.resident.isHidden())
        self.assertFalse(trigger.enabled)
        self.error.assert_not_called()
        self.assertIsNone(android.capture_method)
        self.assertTrue(self.pc_page.isEnabled())
        self.assertTrue(code_page.isEnabled())
        self.assertIs(self.executor.device_manager, self.pc)
        self.assertIs(self.executor.feature_set, self.features)
        self.assertIs(self.executor.onetime_tasks, self.tasks)
        self.assertIs(self.executor.trigger_tasks, self.triggers)
        self.assertTrue(self.triggers[0].enabled)
        self.assertEqual(self.events.task_list_updated.emit.call_count, 2)

    def test_schedule_skips_engaged_trigger_and_queue_but_not_idle_sampling(self):
        self.switch.pc = Mock()
        trigger = AndroidResidentCombatTask(self.executor, self.og.app)
        self.executor.current_task = trigger
        with patch('src.gui.PlatformSwitch.InfoBar.warning') as warning:
            for engaged, queue in [(True, []), (False, self.tasks), (False, [])]:
                trigger.engaged = engaged
                self.executor.onetime_task_queue = queue
                self.switch.start_at.setDateTime(QDateTime.currentDateTime().addSecs(60))
                self.switch.schedule.setChecked(True)
                self.switch.start_at.setDateTime(QDateTime.currentDateTime().addSecs(-1))
                self.switch.start_scheduled()
                self.assertFalse(self.switch.schedule.isChecked())
            self.assertEqual(warning.call_count, 2)
        self.og.app.start_controller.start.assert_called_once_with(self.executor.get_task_by_class.return_value)

    def test_schedule_starts_once_and_never_queues_or_catches_up(self):
        switch = self.switch
        switch.pc = Mock()
        start = self.og.app.start_controller.start
        routine = self.executor.get_task_by_class.return_value
        with patch('src.gui.PlatformSwitch.InfoBar.warning') as warning:
            for busy, seconds_late in [(True, 1), (False, 65), (False, 1)]:
                self.tasks[0].enabled = busy
                switch.start_at.setDateTime(QDateTime.currentDateTime().addSecs(120))
                switch.schedule.setChecked(True)
                switch.start_scheduled()
                start.assert_not_called()
                switch.start_at.setDateTime(QDateTime.currentDateTime().addSecs(-seconds_late))
                switch.start_scheduled()
                switch.start_scheduled()
                self.assertFalse(switch.timer.isActive())
            self.assertEqual(warning.call_count, 2)
        self.executor.get_task_by_class.assert_called_once_with(AndroidDailyRoutineTask)
        start.assert_called_once_with(routine)

    def test_schedule_reads_daily_team_at_execution_and_refreshes_activity(self):
        switch = self.switch
        switch.pc = Mock()
        routine = AndroidDailyRoutineTask(self.executor, None)
        routine.config = {**routine.default_config, 'Waveplate budget': 40, 'Farm one daily Echo at Wanji': True}
        routine.verified_frame = Mock(return_value=screenshot('cloud_world.png'))
        routine.needs_echo = Mock(return_value=True)
        daily = Mock()
        daily.run.side_effect = [progress(20, 0), progress(60, 40), progress(100, 40)]
        domain = Mock(report={'Waveplates used': 40, 'Pending Waveplates': 0})
        echo = Mock(report={'Combat result': 'Victory'})
        mail, radio = Mock(), Mock()
        mail.run.return_value = {'mail': False}
        radio.run.return_value = {'exp': False, 'levels': False}
        routine.get_task_by_class = {AndroidDailyClaimTask: daily, AndroidDomainTask: domain, AndroidFarmEchoTask: echo,
                                     AndroidMailTask: mail, AndroidRadioTask: radio}.__getitem__
        self.executor.get_task_by_class.return_value = routine
        self.og.app.start_controller.start.side_effect = lambda task: task.run()
        switch.start_at.setDateTime(QDateTime.currentDateTime().addSecs(120))
        switch.schedule.setChecked(True)
        routine.config.update(VERINA_SETTINGS)
        switch.start_at.setDateTime(QDateTime.currentDateTime().addSecs(-1))
        switch.start_scheduled()
        switch.start_scheduled()
        domain.run.assert_called_once_with(
            settings={'Material Selection': 'Shell Credit', 'Waveplate budget': 40, 'Double claim': True},
            team=VERINA_TEAM)
        echo.run.assert_called_once_with(count=1, team=VERINA_TEAM)
        self.assertEqual(daily.run.call_count, 3)
        self.assertTrue(routine.report['completed'])

    def test_refuse_to_switch_while_busy(self):
        for name, value in [('paused', False), ('current_task', self.tasks[0]), ('exclusive_owner', 'MCP')]:
            with self.subTest(name=name), patch.object(self.executor, name, value):
                self.switch.mode.setCurrentIndex(1)
                self.assertEqual(self.switch.mode.currentIndex(), 0)
        self.tasks[0].enabled = True
        self.switch.mode.setCurrentIndex(1)
        self.executor.submit.assert_not_called()
        self.assertIs(self.og.device_manager, self.pc)

    def test_connection_failure_keeps_pc_and_allows_retry(self):
        self.switch.mode.setCurrentIndex(1)
        self.future.set_exception(RuntimeError('offline'))
        self.assertTrue(self.switch.isEnabled())
        self.assertEqual(self.switch.mode.currentIndex(), 0)
        self.assertIs(self.executor.device_manager, self.pc)
        self.assertIs(self.executor.onetime_tasks, self.tasks)
        self.error.assert_called_once()

    def test_cancel_pending_connection_does_not_leave_switch_disabled(self):
        self.switch.mode.setCurrentIndex(1)
        self.future.cancel()
        self.assertTrue(self.switch.isEnabled())
        self.assertIs(self.executor.device_manager, self.pc)
        self.error.assert_called_once()

    def test_task_started_during_connection_releases_unused_device(self):
        self.switch.mode.setCurrentIndex(1)
        self.og.app.start_controller.starting = True
        android = Mock()
        self.future.set_result(android)
        android.close.assert_called_once()
        self.assertIs(self.executor.device_manager, self.pc)
        self.assertEqual(self.switch.mode.currentIndex(), 0)

    def test_task_initialization_failure_restores_original_runtime(self):
        self.switch.mode.setCurrentIndex(1)
        android = Mock()
        with patch.object(self.og.task_manager, 'init_tasks', side_effect=RuntimeError('task failure')):
            self.future.set_result(android)
        android.close.assert_called_once()
        self.assertIs(self.og.device_manager, self.pc)
        self.assertIs(self.executor.feature_set, self.features)
        self.assertIs(self.executor.trigger_tasks, self.triggers)
        self.assertEqual(self.switch.mode.currentIndex(), 0)
