import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok import Box

from src.combat.AndroidTeam import DEFAULT_LINEUP, ORDER_KEY, TEAM_SLOTS, AndroidTeam
from src.task.AndroidDailyRoutineTask import AndroidDailyRoutineTask, daily_budget
from src.task.AndroidDailyTask import AndroidDailyClaimTask, CHESTS
from src.task.AndroidDomainTask import AndroidDomainTask
from src.task.AndroidFarmEchoTask import AndroidFarmEchoTask
from src.task.AndroidRewardTask import AndroidMailTask, AndroidRadioTask
from tests.test_android_daily import screenshot

VERINA_TEAM = AndroidTeam(('hiyuki', 'verina', 'suisui'), (1, 2, 3))
VERINA_SETTINGS = {TEAM_SLOTS[1]: 'verina', ORDER_KEY: '1 → 2 → 3'}


def progress(activity, used, collected=()):
    chests = {level: 'claimed' if level <= activity else 'locked' for level in CHESTS}
    return dict(initial_activity=activity, activity=activity, waveplates=used, chests=chests, collected=collected,
                task_claimable=False)


class TestDailyRoutine(unittest.TestCase):
    def setUp(self):
        self.daily = Mock()
        self.domain = Mock()
        self.echo = Mock()
        self.mail = Mock()
        self.radio = Mock()
        self.mail.run.return_value = {'mail': True}
        self.radio.run.return_value = {'exp': True, 'levels': False}
        self.tasks = {AndroidDailyClaimTask: self.daily, AndroidDomainTask: self.domain, AndroidFarmEchoTask: self.echo,
                      AndroidMailTask: self.mail, AndroidRadioTask: self.radio}
        self.manager = Mock()
        executor = SimpleNamespace(scene=None, device_manager=self.manager)
        self.task = AndroidDailyRoutineTask(executor, None)
        self.task.config = dict(self.task.default_config)
        self.task.get_task_by_class = self.tasks.__getitem__
        self.task.verified_frame = Mock(return_value=screenshot('cloud_world.png'))
        self.daily.run.return_value = progress(20, 0)

    def test_zero_budget_collects_without_combat_and_clears_report_on_repeat(self):
        result = self.task.run()
        self.assertFalse(result['completed'])
        self.assertEqual((result['spent'], result['pending']), (0, 0))
        self.assertTrue(result['mail'])
        self.assertTrue(result['exp'])
        self.assertFalse(result['levels'])
        self.mail.run.return_value = {'mail': False}
        self.daily.run.return_value = progress(140, 180)
        second = self.task.run()
        self.assertTrue(second['completed'])
        self.assertFalse(second['mail'])
        self.assertTrue(result['mail'])
        self.domain.run.assert_not_called()
        self.echo.run.assert_not_called()
        self.manager.device.app_stop.assert_not_called()

    def test_completed_activity_skips_combat_even_with_budget(self):
        self.task.config.update({'Waveplate budget': 480, 'Farm one daily Echo at Wanji': True,
                                 'Close cloud game on completion': True})
        self.daily.run.return_value = progress(100, 0, [80, 100])
        result = self.task.run()
        self.assertEqual(result['collected'], [80, 100])
        self.domain.run.assert_not_called()
        self.echo.run.assert_not_called()
        self.manager.verify_target.assert_called_once_with('com.kuro.cloudgame')
        self.manager.device.app_stop.assert_called_once_with('com.kuro.cloudgame')

    def test_budget_only_rounds_up_the_daily_gap(self):
        self.assertEqual(daily_budget(0, 480, 40), 200)
        self.assertEqual(daily_budget(0, 180, 40), 160)
        self.assertEqual(daily_budget(179, 59, 60), 0)
        self.assertEqual(daily_budget(179, 60, 60), 60)
        self.assertEqual(daily_budget(180, 480, 60), 0)

    def test_standalone_card_limits_do_not_leak_into_routine(self):
        domain = AndroidDomainTask(self.task.executor, None)
        domain.config = {**domain.default_config, 'Waveplate budget': 480, 'Use Liberation': False}
        domain.open_materials = Mock(return_value=240)
        domain.enter = Mock()
        bindings = []
        domain.farm = Mock(side_effect=lambda *_: bindings.append((domain.lineup, domain.config['Use Liberation'])))
        echo = AndroidFarmEchoTask(self.task.executor, None)
        echo.config = {**echo.default_config, 'Repeat Farm Count': 20}
        echo.farm = Mock(side_effect=lambda *_: bindings.append((echo.lineup, echo.config['Use Liberation'])))
        saved = dict(domain.config), dict(echo.config)
        self.tasks.update({AndroidDomainTask: domain, AndroidFarmEchoTask: echo})
        self.task.config.update({**VERINA_SETTINGS, 'Waveplate budget': 60, 'Material Selection': '玄幽东岳无音区',
                                 'Double claim': False, 'Farm one daily Echo at Wanji': True})
        self.task.needs_echo = Mock(return_value=True)
        with patch('src.task.AndroidDomainTask.MuMuTouch') as domain_touch, \
                patch('src.task.AndroidFarmEchoTask.MuMuTouch') as echo_touch:
            self.task.run()
        domain.farm.assert_called_once_with(domain_touch.return_value, 240, 60, False)
        self.assertEqual(domain.once, 60)
        echo.farm.assert_called_once_with(echo_touch.return_value, 1)
        self.assertEqual(bindings, [(VERINA_TEAM, False), (VERINA_TEAM, True)])
        self.assertEqual((domain.config, echo.config), saved)
        self.assertEqual((domain.lineup, echo.lineup), (DEFAULT_LINEUP, DEFAULT_LINEUP))

    def test_legacy_team_is_fixed_until_next_run(self):
        legacy = {'Waveplate budget': 40, 'Farm one daily Echo at Wanji': True}
        self.manager.task_folder = 'instance'
        with patch('ok.util.config.read_json_file', return_value=legacy), patch('ok.util.config.write_json_file'):
            self.task.load_config()
        self.assertEqual(self.task.settings()[1], DEFAULT_LINEUP)
        self.task.needs_echo = Mock(return_value=True)
        self.domain.report = {'Waveplates used': 40, 'Pending Waveplates': 0}
        self.echo.report = {'Combat result': 'Victory', 'Echoes absorbed': 0}
        self.domain.run.side_effect = lambda **_: self.task.config.update(VERINA_SETTINGS)
        self.task.run()
        self.domain.run.assert_called_once_with(
            settings={'Material Selection': 'Shell Credit', 'Waveplate budget': 40, 'Double claim': True},
            team=DEFAULT_LINEUP)
        self.echo.run.assert_called_once_with(count=1, team=DEFAULT_LINEUP)
        self.assertEqual(self.daily.run.call_count, 3)
        self.task.run()
        self.echo.run.assert_called_with(count=1, team=VERINA_TEAM)
        self.assertEqual(self.echo.run.call_count, 2)

    def test_refresh_after_domain_prevents_unneeded_echo(self):
        self.task.config.update({'Material Selection': '玄幽东岳无音区', 'Double claim': False,
                                 'Waveplate budget': 480, 'Farm one daily Echo at Wanji': True})
        self.daily.run.side_effect = [progress(40, 80, [20, 40]), progress(100, 180, [60, 80, 100])]
        self.domain.report = {'Waveplates used': 120, 'Pending Waveplates': 0, 'current_stamina': 7}
        result = self.task.run()
        settings = self.domain.run.call_args.kwargs['settings']
        self.assertEqual(settings['Waveplate budget'], 120)
        self.assertEqual(settings['Material Selection'], '玄幽东岳无音区')
        self.assertFalse(settings['Double claim'])
        self.assertEqual(self.task.config['Waveplate budget'], 480)
        self.assertEqual(result['spent'], 120)
        self.assertEqual(result['collected'], list(CHESTS))
        self.assertEqual(result['initial_activity'], 40)
        self.assertTrue(result['completed'])
        self.echo.run.assert_not_called()

    def test_unknown_progress_never_authorizes_spending_or_exit(self):
        self.task.config.update({'Waveplate budget': 480, 'Close cloud game on completion': True})
        self.daily.run.return_value = progress(20, None)
        self.assertFalse(self.task.run()['completed'])
        self.domain.run.assert_not_called()
        self.manager.device.app_stop.assert_not_called()
        self.daily.run.return_value['chests'][40] = 'unknown'
        with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
            self.task.run()
        self.mail.run.assert_called_once()

    def test_unreadable_task_row_stops_before_combat_and_other_rewards(self):
        self.task.config.update({'Waveplate budget': 40, 'Farm one daily Echo at Wanji': True,
                                 'Close cloud game on completion': True})
        self.task.needs_echo = Mock()
        self.daily.run.return_value = dict(progress(0, 40), task_claimable=None)
        with self.assertRaisesRegex(RuntimeError, 'first daily') as error:
            self.task.run()
        self.assertEqual(self.task.info['End reason'], str(error.exception))
        self.assertEqual((self.task.report['spent'], self.task.report['pending']), (0, 0))
        self.assertFalse(self.task.report['completed'])
        self.domain.run.assert_not_called()
        self.task.needs_echo.assert_not_called()
        self.echo.run.assert_not_called()
        self.mail.run.assert_not_called()
        self.radio.run.assert_not_called()
        self.manager.device.app_stop.assert_not_called()

    def test_unknown_task_row_after_domain_preserves_spend_and_stops(self):
        self.task.config.update({'Waveplate budget': 40, 'Farm one daily Echo at Wanji': True})
        self.daily.run.side_effect = [progress(20, 40), dict(progress(20, 80), task_claimable=None)]
        self.domain.report = {'Waveplates used': 40, 'Pending Waveplates': 0}
        with self.assertRaisesRegex(RuntimeError, 'first daily'):
            self.task.run()
        self.assertEqual((self.task.report['spent'], self.task.report['pending']), (40, 0))
        self.echo.run.assert_not_called()
        self.mail.run.assert_not_called()
        self.radio.run.assert_not_called()

    def test_unknown_task_row_at_target_allows_confirmed_completion(self):
        self.task.config.update({'Waveplate budget': 40, 'Farm one daily Echo at Wanji': True,
                                 'Close cloud game on completion': True})
        self.daily.run.return_value = dict(progress(100, 40), task_claimable=None)
        self.assertTrue(self.task.run()['completed'])
        self.domain.run.assert_not_called()
        self.echo.run.assert_not_called()
        self.mail.run.assert_called_once()
        self.radio.run.assert_called_once()
        self.manager.device.app_stop.assert_called_once_with('com.kuro.cloudgame')

    def test_unreadable_activity_with_locked_chests_stops_before_combat(self):
        self.task.config.update({**VERINA_SETTINGS, 'Waveplate budget': 40, 'Farm one daily Echo at Wanji': True})
        self.daily.run.return_value = dict(progress(0, 0), initial_activity=None, activity=None, task_claimable=True)
        with self.assertRaisesRegex(RuntimeError, 'Daily rewards unconfirmed'):
            self.task.run()
        self.assertEqual((self.task.report['spent'], self.task.report['pending']), (0, 0))
        self.domain.run.assert_not_called()
        self.echo.run.assert_not_called()
        self.mail.run.assert_not_called()

    def test_interrupted_claim_preserves_pending_and_stops(self):
        self.task.config.update({'Waveplate budget': 200, 'Close cloud game on completion': True})
        self.domain.report = {'Waveplates used': 80, 'Pending Waveplates': 40}
        self.domain.run.side_effect = RuntimeError('lost receipt')
        with self.assertRaisesRegex(RuntimeError, 'lost receipt'):
            self.task.run()
        self.assertEqual(self.task.report['spent'], 80)
        self.assertEqual(self.task.report['pending'], 40)
        self.domain.run.assert_called_once()
        self.mail.run.assert_not_called()
        self.manager.device.app_stop.assert_not_called()

    def test_pending_without_exception_blocks_all_followup(self):
        self.task.config.update({**VERINA_SETTINGS, 'Waveplate budget': 200, 'Farm one daily Echo at Wanji': True,
                                 'Close cloud game on completion': True})
        self.domain.report = {'Waveplates used': 40, 'Pending Waveplates': 40}
        self.task.needs_echo = Mock(return_value=True)
        with self.assertRaisesRegex(RuntimeError, 'debit unconfirmed'):
            self.task.run()
        self.assertEqual((self.task.report['spent'], self.task.report['pending']), (40, 40))
        self.domain.run.assert_called_once()
        self.daily.run.assert_called_once()
        self.task.needs_echo.assert_not_called()
        self.echo.run.assert_not_called()
        self.mail.run.assert_not_called()
        self.radio.run.assert_not_called()
        self.manager.device.app_stop.assert_not_called()

    def test_only_confirmed_incomplete_echo_triggers_one_boss(self):
        self.task.config['Farm one daily Echo at Wanji'] = True
        self.task.open_daily = Mock()
        self.task.first_page = Mock()
        self.task.scroll_thumb = Mock(return_value=(275, 438))
        self.task.return_to_world = Mock()
        title = Box(300, 155, 130, 20, name='获得任意1个声骸')
        self.task.ocr = Mock(side_effect=[[title, Box(300, 277, 40, 20, name='0/1')],
                                         [title, Box(300, 185, 40, 20, name='1/1')],
                                         [title, Box(300, 185, 40, 20, name='0/1')]])
        self.task.run()
        self.task.run()
        self.echo.run.assert_not_called()
        self.echo.report = {'Combat result': 'Victory', 'Echoes absorbed': 0}
        self.assertFalse(self.task.run()['completed'])
        self.echo.run.assert_called_once_with(count=1, team=DEFAULT_LINEUP)
        self.assertEqual(self.daily.run.call_count, 4)

    def test_unconfirmed_echo_or_mail_blocks_following_steps(self):
        self.task.config['Farm one daily Echo at Wanji'] = True
        self.task.needs_echo = Mock(return_value=True)
        self.echo.report = {'Combat result': 'Unknown', 'End reason': 'Absorption unconfirmed'}
        with self.assertRaisesRegex(RuntimeError, 'Absorption'):
            self.task.run()
        self.mail.run.assert_not_called()
        self.task.config['Farm one daily Echo at Wanji'] = False
        self.mail.run.side_effect = RuntimeError('mail blocked')
        with self.assertRaisesRegex(RuntimeError, 'mail blocked'):
            self.task.run()
        self.radio.run.assert_not_called()

    def test_invalid_settings_rejected_before_actions(self):
        for key, value in [('Waveplate budget', True), ('Waveplate budget', 481), ('Waveplate budget', -1),
                           ('Material Selection', 'unknown'), ('Double claim', 1),
                           ('Farm one daily Echo at Wanji', '1'), ('Close cloud game on completion', 1)]:
            self.task.config = {**self.task.default_config, key: value}
            with self.assertRaises(ValueError):
                self.task.run()
        self.task.verified_frame.assert_not_called()
        self.daily.run.assert_not_called()

    def test_incomplete_or_unverified_team_rejected_before_actions(self):
        for config in ({TEAM_SLOTS[0]: 'hiyuki'}, {ORDER_KEY: '1 → 2 → 3'},
                       {**self.task.default_config, TEAM_SLOTS[1]: 'verina'},
                       {**self.task.default_config, TEAM_SLOTS[2]: 'lucilla'}):
            self.task.config = config
            with self.subTest(config=config), self.assertRaises(ValueError):
                self.task.run()
        self.task.verified_frame.assert_not_called()
        self.daily.run.assert_not_called()
