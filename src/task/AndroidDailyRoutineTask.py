"""Chain verified Android tasks without changing the standalone cards' settings."""

from ok import Box

from src.combat.AndroidTeam import ORDER_KEY, add_team_settings, farm_team
from src.task.AndroidAutoCombatTask import enemy_visible
from src.task.AndroidDailyTask import AndroidDailyClaimTask, AndroidDailyTask
from src.task.AndroidDomainTask import AndroidDomainTask, TARGETS, single_cost
from src.task.AndroidFarmEchoTask import AndroidFarmEchoTask
from src.task.AndroidRewardTask import AndroidMailTask, AndroidRadioTask
from src.task.AndroidTask import PACKAGES, read_number


def daily_budget(used, limit, once):
    # Only the last indivisible claim may cross 180. Never round the user's limit up.
    if used is None or used >= 180:
        return 0
    claims = (180 - used + once - 1) // once
    return min(claims, limit // once) * once


class AndroidDailyRoutineTask(AndroidDailyTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Daily routine'
        self.description = ('Collect daily, mail and Podcast rewards. Optional IPC combat uses this card’s team '
                            'and each combat card’s Liberation setting.')
        self.default_config = {
            'Waveplate budget': 0, 'Material Selection': 'Shell Credit', 'Double claim': True,
            'Farm one daily Echo at Wanji': False, 'Close cloud game on completion': False,
        }
        self.config_type['Material Selection'] = {'type': 'drop_down', 'options': list(TARGETS)}
        self.config_description = {
            'Waveplate budget': 'Current Waveplates only (0-480 per run).',
            'Farm one daily Echo at Wanji': 'Try once only if activity is below 100 and the Echo task shows 0/1.',
        }
        add_team_settings(self)
        self.config_description[ORDER_KEY] = ('Hiyuki, Lucilla, Suisui (1 → 3 → 2) or '
                                              'Hiyuki, Verina, Suisui (1 → 2 → 3).')

    def settings(self):
        # Snapshot at execution, even for a scheduled run. Validate before filling missing slots.
        current = dict(self.config)
        team = farm_team(current)
        settings = {**self.default_config, **current}
        budget = settings['Waveplate budget']
        flags = ('Double claim', 'Farm one daily Echo at Wanji', 'Close cloud game on completion')
        valid_budget = type(budget) is int and 0 <= budget <= 480
        if not valid_budget or any(type(settings[key]) is not bool for key in flags):
            raise ValueError('Invalid daily routine settings')
        if settings['Material Selection'] not in TARGETS:
            raise ValueError('Invalid material selection')
        return settings, team

    def collect_daily(self):
        self.info_set('Current step', 'Collect daily rewards')
        progress = self.get_task_by_class(AndroidDailyClaimTask).run()
        self.report.setdefault('initial_activity', progress['initial_activity'])
        points = progress['activity']
        used = progress['waveplates']
        self.report.update(activity=points, chests=progress['chests'], waveplates=used)
        self.report['collected'].extend(progress['collected'])
        self.info_set('Daily activity', f"{self.report['initial_activity']} → {points}")
        self.info_set('Chests collected this run', self.report['collected'] or '—')
        self.info_set('Daily Waveplate progress', f'{used}/180' if used is not None else '?')
        if not self.consistent(progress) or 'ready' in progress['chests'].values():
            raise RuntimeError('Daily rewards unconfirmed')
        # An unreadable first row may still offer enough free points to finish.
        self.report['needs_combat'] = points < 100 and progress['task_claimable'] is False

    def echo_progress(self, frame):
        # Several tasks have a 0/1 counter. Match the title and only read its own row.
        labels = self.ocr(frame=frame, box=Box(280, 139, 340, 432), threshold=0.85)
        for label in labels:
            if label.name == '获得任意1个声骸':
                counters = [box for box in labels if 18 <= box.y - label.y <= 40]
                return read_number(counters, r'([01])/1')

    def needs_echo(self):
        self.open_daily()
        frame = self.first_page()
        value = None
        for _ in range(5):
            value = self.echo_progress(frame)
            thumb = self.scroll_thumb(frame)
            if value is not None or not thumb or thumb[1] >= 434:
                break
            frame = self.scroll_tasks(to_top=False)
            if frame is None:
                break
        self.return_to_world()
        self.info_set('Daily Echo progress', f'{value}/1' if value is not None else '?')
        return value == 0

    def run_domain(self, settings, *, team):
        category, _ = TARGETS[settings['Material Selection']]
        budget = daily_budget(self.report['waveplates'], settings['Waveplate budget'], single_cost(category))
        if not budget:
            return
        self.info_set('Current step', 'Waveplate challenges')
        domain = self.get_task_by_class(AndroidDomainTask)
        try:
            domain.run(settings={'Material Selection': settings['Material Selection'], 'Waveplate budget': budget,
                                 'Double claim': settings['Double claim']}, team=team)
        finally:
            # Keep uncertain debits visible even when the receipt never arrived.
            result = domain.report or {}
            self.report['domain'] = result
            for key in ('Waveplates used', 'Pending Waveplates', 'current_stamina', 'back_up_stamina', 'End reason'):
                if key in result:
                    self.info_set(key, result[key])
        if result.get('Pending Waveplates'):
            raise RuntimeError('Waveplate debit unconfirmed')
        if result['Waveplates used']:
            self.collect_daily()

    def run_echo(self, *, team):
        self.info_set('Current step', 'Farm Echo at Wanji')
        farm = self.get_task_by_class(AndroidFarmEchoTask)
        try:
            farm.run(count=1, team=team)
        finally:
            result = farm.report or {}
            self.report['echo'] = result
            for key in ('Boss defeats', 'Echoes absorbed', 'Combat result'):
                if key in result:
                    self.info_set(key, result[key])
        if result['Combat result'] != 'Victory':
            raise RuntimeError(result['End reason'])
        self.collect_daily()

    def run(self):
        self.info_clear()
        self.report = {'completed': False, 'collected': []}
        self.info_set('Waveplates used', 0)
        self.info_set('Pending Waveplates', 0)
        try:
            settings, team = self.settings()
            if enemy_visible(self.verified_frame('world'), in_combat=True):
                raise RuntimeError('Start in the open world outside combat')
            self.collect_daily()
            if self.report['needs_combat']:
                self.run_domain(settings, team=team)
            check_echo = self.report['needs_combat'] and settings['Farm one daily Echo at Wanji']
            if check_echo and self.needs_echo():
                self.run_echo(team=team)

            self.info_set('Current step', 'Collect mail rewards')
            self.report.update(self.get_task_by_class(AndroidMailTask).run())
            self.info_set('Mail rewards collected', 'Yes' if self.report['mail'] else 'No')
            self.info_set('Current step', 'Collect Pioneer Podcast rewards')
            self.report.update(self.get_task_by_class(AndroidRadioTask).run())
            self.info_set('Podcast EXP collected', 'Yes' if self.report['exp'] else 'No')
            self.info_set('Podcast level rewards collected', 'Yes' if self.report['levels'] else 'No')
            completed = all(state == 'claimed' for state in self.report['chests'].values())
            if completed and settings['Close cloud game on completion']:
                self.verified_frame('world')
                manager = self.executor.device_manager
                manager.verify_target(PACKAGES['cloud'])
                manager.device.app_stop(PACKAGES['cloud'])
            self.report['completed'] = completed
            self.info_set('Current step', 'Daily Task Completed' if completed else 'Daily activity incomplete')
        except Exception as error:
            self.info_set('End reason', str(error) or type(error).__name__)
            raise
        finally:
            self.report['spent'] = self.info['Waveplates used']
            self.report['pending'] = self.info['Pending Waveplates']
        return self.report
