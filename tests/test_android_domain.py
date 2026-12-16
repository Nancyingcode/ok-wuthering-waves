from itertools import count
from unittest.mock import Mock, call, patch

from onnxocr.onnx_paddleocr import ONNXPaddleOcr

from src.combat.AndroidTeam import FARM_TEAMS, ORDER_KEY, TEAM_SLOTS, AndroidTeam, configured_team
from src.combat.MuMuTouch import MuMuTouch
from src.mumu import daily_config
from src.task.AndroidAutoCombatTask import CombatInputUnconfirmed, CombatLayoutUnconfirmed, CombatStop
from src.task.AndroidDomainTask import AndroidDomainTask, beacon_x, claim_cost
from tests.test_android_combat import AndroidCombatCase
from tests.test_android_daily import screenshot


class TestAndroidDomain(AndroidCombatCase):
    task_class = AndroidDomainTask

    def setUp(self):
        super().setUp()
        self.task.config = dict(self.task.default_config)
        self.task.once = 40
        self.task.click = Mock()
        self.task.click_box = Mock()
        self.task.info.update({'Waveplates used': 0, 'back_up_stamina': 50})

    def test_budget_and_current_both_limit_claim(self):
        for once in (40, 60):
            for current in range(0, 481, 5):
                for budget in (0, once - 1, once, 2 * once - 1, 2 * once, 480):
                    for double in (False, True):
                        amount = claim_cost(current, budget, once, double)
                        self.assertLessEqual(amount, min(current, budget))
                        self.assertIn(amount, (0, once, once * 2) if double else (0, once))
                        self.assertEqual(amount > 0, min(current, budget) >= once)
        self.assertEqual(claim_cost(80, 80, 40, True), 80)

    def test_bad_config_stops_before_input(self):
        t = self.task
        t.open_materials = Mock()
        for key, value in [('Waveplate budget', v) for v in (True, -1, 481, '80', 0.1)] + [('Double claim', 1)]:
            t.config = {**t.default_config, key: value}
            with self.assertRaises(ValueError):
                t.run()
            self.assertEqual(t.report['Waveplates used'], 0)
        t.open_materials.assert_not_called()

    def test_zero_budget_and_insufficient_balance_close_guide(self):
        t = self.task
        t.enter = Mock()
        t.wait_page = Mock(return_value='world')
        t.next_frame.return_value = screenshot('materials.png')
        for team in FARM_TEAMS:
            for budget, current in [(0, 200), (39, 240), (480, 39)]:
                t.config['Waveplate budget'] = budget
                t.open_materials = Mock(return_value=current)
                self.assertEqual(t.run(team=team)['Waveplates used'], 0)
                self.assertEqual(t.click_box.call_args.args[0].name, 'guide_close')
        t.enter.assert_not_called()
        t.click.assert_not_called()

    def test_card_and_explicit_team_are_independent(self):
        t = self.task
        original, second = FARM_TEAMS
        self.assertEqual(configured_team(t.default_config), original)
        t.config.update({TEAM_SLOTS[1]: 'verina', ORDER_KEY: '1 → 2 → 3', 'Use Liberation': False,
                         'Waveplate budget': 40})
        saved = dict(t.config)
        seen = []
        t.open_materials = Mock(return_value=200)
        t.enter = Mock()
        t.farm = lambda *_: seen.append((t.lineup, t.config['Use Liberation']))
        t.run()
        t.run(settings={'Waveplate budget': 80, 'Use Liberation': True}, team=original)
        t.run()
        self.assertEqual(seen, [(second, False), (original, False), (second, False)])
        self.assertEqual(t.config, saved)

    def test_unverified_orders_stop_before_navigation(self):
        t = self.task
        t.open_materials = Mock()
        t.config[ORDER_KEY] = '1 → 2 → 3'
        for team in (None, False, AndroidTeam(FARM_TEAMS[1].slots)):
            with self.assertRaises(ValueError):
                t.run(team=team)
            self.assertEqual(t.report['Waveplates used'], 0)
        t.open_materials.assert_not_called()
        t.click_box.assert_not_called()
        self.down.assert_not_called()

    def test_double_then_single_with_regeneration_and_budget_remainder(self):
        t = self.task
        t.begin_round = Mock()
        t.find_reward = Mock()
        t.wait_screen = Mock(side_effect=[(205, 50), (125,), (126, 50), (86,)])
        t.finish_round = Mock()
        t.farm(Mock(), 205, 130, True)
        self.assertEqual(t.info['Waveplates used'], 120)
        self.assertEqual(t.info['current_stamina'], 86)
        self.assertEqual(t.click.call_args_list, [call(875, 452, after_sleep=2), call(465, 452, after_sleep=2)])
        self.assertEqual(t.finish_round.call_args_list, [call(True), call(False)])

    def test_full_tacet_budget_exits_after_four_double_claims(self):
        t = self.task
        t.once = 60
        t.begin_round = Mock()
        t.find_reward = Mock()
        t.finish_round = Mock()
        t.wait_screen = Mock(side_effect=[(480, 50), (360,), (360, 50), (240,), (240, 50), (120,), (120, 50), (0,)])
        t.farm(Mock(), 480, 480, True)
        self.assertEqual(t.info['Waveplates used'], 480)
        self.assertEqual(t.finish_round.call_args_list, [call(True)] * 3 + [call(False)])

    def test_combat_interruption_only_retreats_before_reward(self):
        t = self.task
        t.retreat = Mock()
        t.begin_round = Mock(side_effect=CombatInputUnconfirmed('switch'))
        with self.assertRaises(CombatInputUnconfirmed):
            t.farm(Mock(), 200, 180, True)
        t.retreat.assert_called_once()
        t.begin_round.side_effect = CombatStop('Disconnected', 'lost connection')
        with self.assertRaises(CombatStop):
            t.farm(Mock(), 200, 180, True)
        t.retreat.assert_called_once()
        t.click.assert_not_called()

    def timed_domain(self):
        frame = screenshot('domain_switch.png')
        frame[80:125, 550:750] = screenshot('domain_wave.png')[80:125, 550:750]
        return frame

    def test_action_layout_loss_releases_touch_and_retreats_before_reward(self):
        t = self.task
        timed = self.timed_domain()
        touch = MuMuTouch(self.executor)

        def fight(contact, practice):
            t.engaged_at = 1
            with contact.finger(1, 202, 544):
                t.action_frame('suisui', 100, practice)

        def click_box(*args, **kwargs):
            self.assertFalse(touch.active)
            self.up.assert_called_once_with(42, 0, 1)

        t.open_materials = Mock(return_value=200)
        t.enter = Mock()
        t.approach_start = Mock()
        t.fight = fight
        t.guarded_frame = Mock(return_value=None)
        t.next_frame.side_effect = [timed, None, timed, self.world, self.world, self.world]
        t.label = Mock(side_effect=['确认离开', '确认'])
        t.click_box.side_effect = click_box
        t.find_reward = Mock()
        t.claim = Mock()
        with patch('src.task.AndroidDomainTask.MuMuTouch', return_value=touch), \
                patch('src.task.AndroidAutoCombatTask.monotonic', side_effect=count(step=2)), \
                self.assertRaisesRegex(RuntimeError, 'Expected the default combat touch layout') as failure:
            t.run(settings={'Waveplate budget': 40})
        self.assertEqual(t.report['End reason'], str(failure.exception))
        self.assertEqual(t.report['Waveplates used'], 0)
        self.assertFalse(t.report.get('Pending Waveplates'))
        t.find_reward.assert_not_called()
        t.claim.assert_not_called()
        t.click.assert_not_called()
        self.down.assert_called_once()
        self.assertEqual(t.click_box.call_count, 2)
        self.assertEqual(t.click_box.call_args_list[0].args[0].name, 'domain_exit')
        t.click_box.assert_called_with('确认', raise_if_not_found=True, after_sleep=2)
        self.assertEqual(t.next_frame.call_count, 6)
        self.assertEqual(t.report['Retreat'], 'Returned to open world')

    def test_retreat_requires_timed_exit_and_both_confirmation_labels(self):
        t = self.task
        timed = self.timed_domain()
        missing_exit = timed.copy()
        missing_exit[:80, :100] = 0
        cases = [(None, [], 0), (missing_exit, [], 0), (screenshot('domain_switch.png'), [], 0),
                 (timed, [None], 1), (timed, ['确认离开', None], 1)]
        for frame, labels, clicks in cases:
            with self.subTest(labels=labels, clicks=clicks):
                t.click_box.reset_mock()
                t.info.pop('Retreat', None)
                error = CombatLayoutUnconfirmed('layout')
                t.begin_round = Mock(side_effect=error)
                t.next_frame.return_value = frame
                t.label = Mock(side_effect=labels)
                with self.assertRaises(CombatLayoutUnconfirmed) as failure:
                    t.farm(MuMuTouch(self.executor), 200, 40, True)
                self.assertIs(failure.exception, error)
                self.assertEqual(t.click_box.call_count, clicks)
                self.assertIn('take over', t.info['Retreat'])
                self.assertEqual(t.info['Waveplates used'], 0)
                t.click.assert_not_called()

    def test_timed_hud_after_confirmation_does_not_prove_retreat(self):
        t = self.task
        timed = self.timed_domain()
        still_inside = self.world.copy()
        still_inside[80:125, 550:750] = timed[80:125, 550:750]
        self.assertTrue(t.in_world(still_inside))
        t.begin_round = Mock(side_effect=CombatStop('Timeout', 'Combat time limit'))
        t.next_frame.side_effect = [timed, self.world, still_inside, still_inside]
        t.label = Mock(side_effect=['确认离开', '确认'])
        with patch('src.task.AndroidDomainTask.monotonic', side_effect=count(step=25)), \
                self.assertRaisesRegex(CombatStop, 'Combat time limit'):
            t.farm(MuMuTouch(self.executor), 200, 40, True)
        self.assertEqual(t.click_box.call_count, 2)
        self.assertIn('take over', t.info['Retreat'])
        t.click.assert_not_called()

    def test_interrupted_retreat_does_not_confirm_on_changed_connection(self):
        t = self.task
        t.begin_round = Mock(side_effect=CombatLayoutUnconfirmed('layout'))
        t.next_frame.side_effect = [self.timed_domain(), self.world]
        t.click_box.side_effect = lambda *args, **kwargs: setattr(self.ipc, 'connect_id', 43)
        t.label = Mock(side_effect=['确认离开', '确认'])
        with self.assertRaisesRegex(RuntimeError, 'connection changed'):
            t.farm(MuMuTouch(self.executor), 200, 40, True)
        t.click_box.assert_called_once()
        t.click.assert_not_called()
        self.assertEqual(t.info['Combat interruption'], 'layout')

    def test_unrelated_errors_and_pending_debits_never_retreat(self):
        t = self.task
        t.retreat = Mock()
        t.find_reward = Mock()
        for message in ('Expected the default combat touch layout', 'Gesture interrupted', 'focus lost',
                        'MuMu IPC connection changed', 'MuMu IPC finger 1 release failed'):
            error = RuntimeError(message)
            t.begin_round = Mock(side_effect=error)
            with self.assertRaises(RuntimeError) as failure:
                t.farm(Mock(), 200, 40, False)
            self.assertIs(failure.exception, error)
        t.info['Pending Waveplates'] = 40
        t.begin_round = Mock(side_effect=CombatInputUnconfirmed('switch'))
        with self.assertRaises(CombatInputUnconfirmed):
            t.farm(Mock(), 200, 40, False)
        self.assertEqual(t.info['Pending Waveplates'], 40)
        t.find_reward.assert_not_called()
        t.click.assert_not_called()
        t.retreat.assert_not_called()

    def test_interruption_after_debit_never_retreats_or_reclaims(self):
        t = self.task
        t.retreat = Mock()
        t.begin_round = Mock()
        t.find_reward = Mock()
        t.wait_screen = Mock(side_effect=[(200, 50), (160,)])
        t.finish_round = Mock(side_effect=CombatStop('Timeout', 'Settlement changed'))
        with self.assertRaises(CombatStop):
            t.farm(Mock(), 200, 40, False)
        t.click.assert_called_once_with(465, 452, after_sleep=2)
        t.retreat.assert_not_called()
        self.assertEqual(t.info['Waveplates used'], 40)
        self.assertEqual(t.info['Pending Waveplates'], 0)
        self.assertEqual(t.info['current_stamina'], 160)

    def test_insufficient_or_changed_counters_never_confirm(self):
        t = self.task
        for current, counter in [(39, (39, 50)), (80, (79, 50)), (80, (80, 49)), (80, (180, 50))]:
            t.wait_screen = Mock(return_value=counter)
            with self.assertRaises(RuntimeError):
                t.claim(current, 480, True)
        t.click.assert_not_called()

    def test_unconfirmed_charge_never_retried_or_counted(self):
        t = self.task

        def open_materials():
            t.info_set('back_up_stamina', 50)
            return 205

        t.open_materials = open_materials
        t.enter = Mock()
        t.begin_round = Mock()
        t.find_reward = Mock()
        t.finish_round = Mock()
        t.retreat = Mock()
        saved = dict(t.config)
        for team in FARM_TEAMS:
            t.click.reset_mock()
            t.wait_screen = Mock(side_effect=[(205, 50), RuntimeError('refill or unknown dialog')])
            with self.assertRaisesRegex(RuntimeError, 'unknown dialog'):
                t.run(settings={'Waveplate budget': 480}, team=team)
            t.click.assert_called_once()
            self.assertEqual(t.report['Waveplates used'], 0)
            self.assertEqual(t.report['Pending Waveplates'], 80)
            self.assertEqual(t.config, saved)
            self.assertEqual(t.lineup, AndroidTeam())
        t.finish_round.assert_not_called()
        t.retreat.assert_not_called()

    def test_mismatched_debit_never_continues(self):
        t = self.task
        t.wait_screen = Mock(side_effect=[(205, 50), (125,)])
        with self.assertRaisesRegex(RuntimeError, 'debit'):
            t.claim(205, 40, False)
        t.click.assert_called_once()
        self.assertEqual(t.info['Pending Waveplates'], 40)

    def test_exit_and_jump_confirm_switch_without_sprint(self):
        frame = screenshot('domain_switch.png')
        self.assertTrue(self.task.ready(frame))
        frame[:90, :100] = 0
        self.assertFalse(self.task.ready(frame))

    def test_restart_locates_beam_without_tracker(self):
        frame = screenshot('domain_restart.png')
        self.assertTrue(310 < beacon_x(frame) < 390)
        frame[:, 90:1190] = 0
        self.assertIsNone(beacon_x(frame))

    def test_restart_centres_tinted_beam_before_moving(self):
        t = self.task
        touch = Mock()
        beam = screenshot('domain_forgery_beam.png')
        self.assertTrue(320 < beacon_x(beam) < 390)
        t.combat_frame = Mock(side_effect=[beam, beam[:, ::-1].copy(), screenshot('domain_start.png')])
        t.inside_domain = Mock(return_value=True)
        t.label = Mock(return_value=None)
        t.turn = Mock()
        t.move = Mock()
        t.approach_start(touch)
        self.assertEqual(t.turn.call_args_list, [call(touch, -75), call(touch, 75)])
        t.move.assert_not_called()
        t.click_box.assert_called_once()

    def test_wave_timer_keeps_fight_active(self):
        t = self.task
        frame = screenshot('domain_combat.png')
        self.assertTrue(t.target_visible(frame, in_combat=True))
        t.combat_frame = Mock(return_value=frame)
        with self.assertRaisesRegex(RuntimeError, 'still active'):
            t.find_reward(Mock())
        t.click_box.assert_not_called()
        self.assertFalse(t.target_visible(self.world, in_combat=False))

    def test_forgery_red_scenery_does_not_block_reward_approach(self):
        t = self.task
        frame = screenshot('domain_forgery_drop.png')
        t.combat_frame = Mock(side_effect=[frame, self.world, self.world])
        t.reward_prompt = Mock(side_effect=[None, 'claim', 'claim'])
        t.move = Mock()
        t.find_reward(Mock())
        t.move.assert_called_once()
        t.click_box.assert_called_once_with('claim', raise_if_not_found=True, after_sleep=0.8)


class TestDomainTeamReplay(AndroidCombatCase):
    task_class = AndroidDomainTask

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ocr = ONNXPaddleOcr(use_angle_cls=False, **daily_config()['ocr']['params'])

    def setUp(self):
        super().setUp()
        self.executor.config['ocr'] = {'default': daily_config()['ocr']}
        self.executor.ocr_lib = lambda _: self.ocr
        self.executor.ocr_po_translation = None
        self.executor.text_fix = {}
        t = self.task
        t.config = {**t.default_config, 'Use Liberation': False}
        t.click = Mock()
        t.click_box = Mock()
        t.title = '影造圆庭·凝率'
        self.original = screenshot('domain_tacet_team.png')
        self.second = screenshot('domain_tacet_verina_team.png')

    def test_title_portraits_and_names_must_agree_in_each_slot(self):
        t = self.task
        for team, party, wrong in ((FARM_TEAMS[0], self.original, self.second),
                                   (FARM_TEAMS[1], self.second, self.original)):
            with self.subTest(team=team), t.use_team(team):
                self.assertEqual(t.team_button(party).name, '开启挑战')
                self.assertIsNone(t.team_button(wrong))
                missing_title = party.copy()
                missing_title[:100] = 0
                self.assertIsNone(t.team_button(missing_title))
                for x in (210, 585, 960):
                    for y, bottom in ((110, 320), (535, 590)):
                        missing = party.copy()
                        missing[y:bottom, x:x + 245] = 0
                        self.assertIsNone(t.team_button(missing))
                swapped = party.copy()
                swapped[:, 585:830], swapped[:, 960:1205] = party[:, 960:1205], party[:, 585:830]
                self.assertIsNone(t.team_button(swapped))
                with patch.object(t, 'title', '影造圆庭'):
                    self.assertIsNone(t.team_button(party))

    def test_wrong_team_never_starts_challenge(self):
        t = self.task
        t.open_materials = Mock(return_value=127)
        t.farm = Mock()
        t.next_frame.side_effect = [screenshot('domain_tacet.png')] * 2 + [self.original]
        settings = {'Material Selection': '玄幽东岳无音区', 'Waveplate budget': 120}
        with patch('src.task.AndroidDomainTask.monotonic', side_effect=count(step=5)), \
                self.assertRaisesRegex(RuntimeError, 'team_button'):
            t.run(settings=settings, team=FARM_TEAMS[1])
        self.assertEqual([c.args[0].name for c in t.click_box.call_args_list], ['无音清剿', 'domain_direct'])
        t.farm.assert_not_called()
        t.click.assert_not_called()
        self.assertEqual(t.lineup, AndroidTeam())

    def test_tacet_wave_switch_claim_restart_and_exit(self):
        t = self.task

        def open_materials():
            t.info_set('back_up_stamina', 0)
            return 127

        t.open_materials = open_materials
        self.enterContext(patch.object(MuMuTouch, 'hold'))
        self.enterContext(patch('src.task.AndroidAutoCombatTask.monotonic', side_effect=count(step=0.2)))
        settings = {'Material Selection': '玄幽东岳无音区', 'Waveplate budget': 120, 'Double claim': False}
        guide = screenshot('domain_tacet.png')
        suisui = self.world.copy()
        suisui[248:310, 1140:1210] = screenshot('combat_switched.png')[156:218, 1140:1210]
        for team, party, world, switched, row in (
                (FARM_TEAMS[0], self.original, self.world, suisui, 278),
                (FARM_TEAMS[1], self.second, screenshot('combat_verina_upper.png'),
                 screenshot('combat_verina_ready.png'), 186)):
            with self.subTest(team=team):
                self.down.reset_mock()
                t.click.reset_mock()
                t.click_box.reset_mock()
                start = world.copy()
                start[:90, :100] = screenshot('domain_exit.png')[:90, :100]
                start[80:125, 550:750] = screenshot('domain_wave.png')[80:125, 550:750]
                end = switched.copy()
                end[180:360, :1060] = screenshot('domain_prompt.png')[180:360, :1060]

                def frames():
                    yield from (guide, guide, party)
                    for dialog, receipt in (('claim', 'restart'), ('second', 'exit')):
                        yield from [start] * 4
                        yield switched
                        # The countdown disappears between the final switch and reward.
                        for _ in range(100):
                            if t.click_box.call_args.args[0].name == '领取奖励':
                                break
                            yield end
                        yield from [screenshot(f'domain_tacet_{dialog}.png')] * 2
                        yield from [screenshot(f'domain_tacet_{receipt}.png')] * 3
                    yield from [world] * 2

                t.next_frame.side_effect = frames()
                report = t.run(settings=settings, team=team)
                self.assertEqual([c.args[3:] for c in self.down.call_args_list], [(1173, row)] * 2)
                self.assertEqual([c.args[0].name for c in t.click_box.call_args_list],
                                 ['无音清剿', 'domain_direct', '开启挑战', '领取奖励', '重新挑战', '领取奖励', '退出副本'])
                self.assertEqual([c.args[:2] for c in t.click.call_args_list], [(465, 452)] * 2)
                self.assertEqual(report['Waveplates used'], 120)
                self.assertEqual(report['Pending Waveplates'], 0)
                self.assertEqual(report['current_stamina'], 8)
                self.assertEqual(t.lineup, AndroidTeam())
