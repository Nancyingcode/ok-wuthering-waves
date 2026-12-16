"""Switch the existing Capture and Tasks pages between PC and MuMu."""

from concurrent.futures import CancelledError
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QDateTime, QSignalBlocker, QTimer, Signal
from PySide6.QtWidgets import QDateTimeEdit, QFileDialog, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CheckBox, ComboBox, FluentIcon, InfoBar, SpinBox, ToolButton

from ok import Config, og
from ok.core.events import communicate
from ok.device.DeviceManager import DeviceManager
from ok.feature.FeatureSet import FeatureSet
from ok.ui.qt.widget.Card import Card
from src.mumu import MuMuDeviceManager, android_config, installed_manager
from src.task.AndroidDailyRoutineTask import AndroidDailyRoutineTask
from src.task.AndroidResidentCombatTask import AndroidResidentCombatTask, android_busy


@dataclass
class Platform:
    manager: DeviceManager
    features: FeatureSet
    tasks: list
    triggers: list

    @classmethod
    def current(cls):
        executor = og.executor
        return cls(executor.device_manager, executor.feature_set, executor.onetime_tasks, executor.trigger_tasks)

    def activate(self):
        executor = og.executor
        self.manager.executor = executor
        og.device_manager = og.ok.device_manager = executor.device_manager = self.manager
        og.ok.feature_set = executor.feature_set = self.features
        executor.onetime_tasks = self.tasks
        executor.trigger_tasks = self.triggers
        executor.trigger_task_index = -1
        executor.reset_scene(check_enabled=False)

    def close(self):
        self.manager.close()
        for task in self.tasks + self.triggers:
            task.on_destroy()


def connect_mumu(manager, index):
    path = Path(manager) if manager else installed_manager()
    folder = Path(Config.config_folder) / 'android' / f'mumu-{index}' / 'configs'
    config = dict(manager=path.resolve(strict=True), index=index, backend='ipc', config_folder=str(folder))
    return MuMuDeviceManager(config, og.exit_event, og.global_config)


class PlatformSwitch(QWidget):
    connected = Signal(object)

    def __init__(self, window):
        super().__init__(window.start_tab)
        self.main = window
        self.pc = None
        self.settings = Config('mumu', {'index': 3, 'manager': ''})
        self.mode = ComboBox()
        self.mode.addItems(['PC', 'Android · MuMu'])
        self.mode.setMinimumWidth(155)
        self.mode.setCurrentIndex(0)
        self.index = SpinBox()
        self.index.setRange(0, 9999)
        self.index.setValue(self.settings['index'])
        self.browse = ToolButton(FluentIcon.FOLDER)
        self.browse.setToolTip(self.settings['manager'] or 'MuMuManager.exe')
        self.status = BodyLabel()
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        layout.addLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(BodyLabel(og.app.tr('Platform')))
        row.addWidget(self.mode)
        row.addSpacing(12)
        row.addWidget(BodyLabel(og.app.tr('MuMu instance')))
        row.addWidget(self.index)
        row.addWidget(self.browse)
        row.addWidget(self.status)
        row.addStretch()
        # The Windows scheduler relaunches in PC mode. Bind this one-shot
        # appointment to the live MuMu session instead of a numeric task index.
        self.schedule = CheckBox(og.app.tr('Schedule daily routine once'))
        self.resident = CheckBox(og.app.tr('Resident auto combat'))
        self.resident.hide()
        self.resident.toggled.connect(self.toggle_resident)
        communicate.task.connect(self.sync_resident)
        communicate.executor_paused.connect(self.pause_resident)
        self.destroyed.connect(lambda: communicate.task.disconnect(self.sync_resident))
        self.destroyed.connect(lambda: communicate.executor_paused.disconnect(self.pause_resident))
        self.start_at = QDateTimeEdit()
        self.start_at.setDisplayFormat('yyyy-MM-dd HH:mm')
        self.schedule.hide()
        self.start_at.hide()
        schedule_row = QHBoxLayout()
        schedule_row.addWidget(self.schedule)
        schedule_row.addWidget(self.start_at)
        schedule_row.addWidget(self.resident)
        schedule_row.addStretch()
        layout.addLayout(schedule_row)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.start_scheduled)
        self.schedule.toggled.connect(self.toggle_schedule)
        window.start_tab.vBoxLayout.insertWidget(1, Card(None, self))
        self.browse.clicked.connect(self.choose_manager)
        self.mode.currentIndexChanged.connect(self.switch)
        self.connected.connect(self.finish_connection)
        og.app.app.aboutToQuit.connect(self.close_inactive_pc)

    def toggle_resident(self, enabled):
        if self.pc is None:
            return
        task = og.executor.get_task_by_class(AndroidResidentCombatTask)
        if enabled:
            # A rapid off/on must not revive a gesture still unwinding on
            # the executor thread. Wait for the old dispatch to finish.
            if task.running and not task.enabled:
                self.sync_resident(task)
                return
            task.enable()
        else:
            task.disable()

    def sync_resident(self, task):
        if self.pc is not None and isinstance(task, AndroidResidentCombatTask) and task in og.executor.trigger_tasks:
            with QSignalBlocker(self.resident):
                self.resident.setChecked(task.enabled)

    def pause_resident(self, paused):
        # Unwind the trigger even when the executor is waiting inside sleep().
        if paused:
            self.resident.setChecked(False)

    def toggle_schedule(self, enabled):
        if enabled and self.start_at.dateTime() <= QDateTime.currentDateTime():
            self.schedule.setChecked(False)
            InfoBar.error('', og.app.tr('Select a future time.'), parent=self.main)
            return
        self.start_at.setEnabled(not enabled)
        if enabled:
            self.timer.start()
        else:
            self.timer.stop()

    def start_scheduled(self):
        now = QDateTime.currentDateTime()
        due = self.start_at.dateTime()
        if not self.schedule.isChecked() or now < due:
            return
        self.schedule.setChecked(False)
        missed = due.secsTo(now) >= 60
        with og.executor.lock:
            if self.pc is not None and not missed and not self.tasks_busy():
                task = og.executor.get_task_by_class(AndroidDailyRoutineTask)
                if task is not None:
                    og.app.start_controller.start(task)
                return
        InfoBar.warning('', og.app.tr('Daily routine skipped. Busy or scheduled time missed.'), parent=self.main)

    def choose_manager(self):
        path, _ = QFileDialog.getOpenFileName(self, 'MuMuManager.exe', self.settings['manager'],
                                              'MuMuManager.exe (MuMuManager.exe)')
        if path:
            self.settings['manager'] = path
            self.browse.setToolTip(path)

    @staticmethod
    def tasks_busy():
        return android_busy(og.executor, og.app.start_controller)

    def check_idle(self):
        handler = og.device_manager.handler
        capture_busy = (not og.executor.paused or handler.executing is not None
                        or handler.task_queue or not self.main.start_tab.start_card.capture_button.isEnabled())
        if capture_busy or og.executor.current_task is not None or self.tasks_busy():
            raise RuntimeError(og.app.tr('Stop tasks and pause capture before switching platforms.'))

    def sync_mode(self):
        with QSignalBlocker(self.mode):
            self.mode.setCurrentIndex(0 if self.pc is None else 1)

    def switch(self, mode):
        self.sync_mode()
        try:
            self.check_idle()
            if mode == 0:
                android = Platform.current()
                self.pc.activate()
                self.pc = None
                android.close()
                self.refresh()
                return

            # MuMuManager and ADB can block for seconds. Keep the current platform
            # intact until the executor has prepared the new capture connection.
            self.setEnabled(False)
            self.status.setText(og.app.tr('Connecting to MuMu…'))
            manager, index = self.settings['manager'], self.index.value()
            job = og.executor.submit(lambda: connect_mumu(manager, index), name='Connect MuMu')
            job.future.add_done_callback(self.connected.emit)
            # A trigger paused inside sleep can hold the executor indefinitely.
            # Future.cancel only cancels pending work, never a connection in progress.
            QTimer.singleShot(3000, job.future.cancel)
        except Exception as error:
            self.failed(error)

    def finish_connection(self, future):
        try:
            manager = future.result()
        except CancelledError:
            self.failed(og.app.tr('Capture is busy. Resume capture, pause it again and retry.'))
            return
        except Exception as error:
            hint = og.app.tr('Start the selected MuMu instance and check the path to MuMuManager.exe.')
            self.failed(f'{hint}\n{error}')
            return

        try:
            # A shortcut or task card may have started capture during the connection.
            self.check_idle()
            self.activate_android(manager)
            self.settings['index'] = manager.index
        except Exception as error:
            if manager is not og.device_manager:
                manager.close()
            self.failed(error)

    def activate_android(self, manager):
        pc = Platform.current()
        config = android_config()
        features = FeatureSet(og.executor.debug, None, 0.002, 0.002, **config['template_matching'])
        android = Platform(manager, features, [], [])
        try:
            # Task initialization reads the active manager's per-instance settings.
            android.activate()
            android.tasks.extend(og.task_manager.init_tasks(config['onetime_tasks']))
            android.triggers.extend(og.task_manager.init_tasks(config['trigger_tasks']))
            for task in android.tasks + android.triggers:
                task.post_init()
            self.resident.setToolTip(og.app.tr(android.triggers[0].description))
            self.pc = pc
            self.refresh()
        except Exception:
            pc.activate()
            if self.pc is not None:
                self.pc = None
                self.refresh()
            raise

    def failed(self, error):
        self.sync_mode()
        self.status.clear()
        self.setEnabled(True)
        InfoBar.error(og.app.tr('Could not switch platforms'), str(error), parent=self.main, duration=6000)

    def refresh(self):
        is_pc = self.pc is None
        self.schedule.setChecked(False)
        self.resident.setChecked(False)
        self.resident.setVisible(not is_pc)
        self.schedule.setVisible(not is_pc)
        self.start_at.setVisible(not is_pc)
        if not is_pc:
            now = QDateTime.currentDateTime()
            self.start_at.setDateTime(now.addSecs(300 - now.time().second()))
        self.sync_mode()
        self.status.clear()
        self.setEnabled(True)
        self.index.setEnabled(is_pc)
        self.browse.setEnabled(is_pc)
        self.main.onetime_tab.close_task_info()
        communicate.task_list_updated.emit()
        communicate.adb_devices.emit(True)
        self.main.start_tab.start_card.update_status()
        # Custom pages and plugin cards can retain direct references to PC tasks.
        shared = (self.main.start_tab, self.main.onetime_tab, self.main.setting_tab, self.main.about_tab,
                  getattr(self.main, 'notification_tab', None))
        stack = self.main.stackedWidget
        for i in range(stack.count()):
            page = stack.widget(i)
            if page not in shared and not getattr(page, 'shared_across_platforms', False):
                page.setEnabled(is_pc)
                self.main.navigationInterface.widget(page.objectName()).setVisible(is_pc)

    def close_inactive_pc(self):
        self.resident.setChecked(False)
        if self.pc is not None:
            self.pc.close()
