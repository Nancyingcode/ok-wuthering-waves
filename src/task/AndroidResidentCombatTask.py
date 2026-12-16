"""Observe the open world between independent, verified encounters."""

from ok import TaskDisabledException, TriggerTask

from src.combat.AndroidTeam import configured_team
from src.task.AndroidAutoCombatTask import AndroidAutoCombatTask, CombatStop, visible_hp


def android_busy(executor, controller):
    current = executor.current_task
    sampling = isinstance(current, AndroidResidentCombatTask) and not current.engaged
    job = executor.current_job
    return (controller.starting or (current is not None and not sampling)
            or bool(executor.onetime_task_queue) or any(task.enabled for task in executor.onetime_tasks)
            or executor.exclusive_owner is not None or (job is not None and not job.future.done()))


class AndroidResidentCombatTask(AndroidAutoCombatTask, TriggerTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Resident auto combat'
        self.description = 'Use the single encounter team and Liberation settings in the open world.'
        self.visible = False
        self.default_config = {'_enabled': False}
        self.config_type = {}
        self.config_description = {}
        self.trigger_interval = 0.5
        self.engaged = False
        self.wait_for_clear = False

    def on_create(self):
        # A previous process may have exited during combat. Require a fresh opt-in.
        self._enabled = False

    def on_destroy(self):
        self.disable()

    def prepare_touch(self):
        # Only the standalone card may navigate to controller settings.
        return self.combat_frame()

    def available(self):
        executor = self.executor
        return (self.enabled and not executor.paused and not executor.exit_event.is_set()
                and not android_busy(executor, self._app.start_controller))

    def sample(self):
        frame = self.guarded_frame()
        if not self.touch_hud(frame) or not self.bright_control(frame, 'world_terminal'):
            return None
        team = self.team(frame, reject_mismatch=True)
        if not team or visible_hp(frame) < 25:
            return None
        active, slots = team
        visible = self.target_visible(frame, in_combat=self.wait_for_clear)
        if self.wait_for_clear:
            return None if visible else active
        if visible and not self.switch_blocked(frame, active, slots):
            return active

    def poll(self):
        if not self.available():
            return
        settings = dict(self.get_task_by_class(AndroidAutoCombatTask).config)
        with self.use_team(configured_team(settings)):
            # Keep both samples inside one dispatch. No candidate survives a
            # one-time task, a paused executor or a change of platform.
            first = self.sample()
            if not first:
                return
            self.sleep(0.12)
            if not self.available() or self.sample() != first:
                return
            if self.wait_for_clear:
                self.wait_for_clear = False
                self.log_info('Previous combat target cleared')
                return
            # The GUI checks the same lock before starting a due appointment.
            with self.executor.lock:
                if not self.available():
                    return
                self.engaged = True
            self.info_clear()
            self.report = None
            self.log_info(f'Resident auto combat: {first}, {self.lineup.rotation}')
            report = self._run_encounter({'Use Liberation': settings.get('Use Liberation', True)})
            if report['Combat result'] != 'Victory':
                raise CombatStop(report['Combat result'], report['End reason'])
            self.wait_for_clear = True

    def run(self):
        try:
            self.poll()
        except Exception as error:
            # Exclusive jobs suspend polling normally. An interrupted fight
            # has an unknown outcome and must not resume on the same target.
            if isinstance(error, TaskDisabledException) and not self.engaged:
                raise
            if self.enabled:
                outcome = error.outcome if isinstance(error, CombatStop) else 'Unknown'
                reason = str(error) or type(error).__name__
                if not self.engaged:
                    self.info_clear()
                self.info_set('Combat result', outcome)
                self.info_set('End reason', reason)
                self.report = dict(self.info)
                self.disable()
                self.notification(f'{self.tr(outcome)} · {self.tr(reason)}', title=self.tr(self.name), error=True)
            if isinstance(error, TaskDisabledException):
                raise
        finally:
            self.engaged = False
        # ok-script 2.0.22 skips current_task cleanup on a truthy trigger
        # return. Yield even after victory until the executor clears it there.
        return False
