from unittest.mock import Mock, call

from src.task.AndroidAutoCombatTask import CombatInputUnconfirmed, CombatStop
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
        for budget, current in [(0, 200), (39, 240), (480, 39)]:
            t.config['Waveplate budget'] = budget
            t.open_materials = Mock(return_value=current)
            self.assertEqual(t.run()['Waveplates used'], 0)
            self.assertEqual(t.click_box.call_args.args[0].name, 'guide_close')
        t.enter.assert_not_called()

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

    def test_insufficient_or_changed_counters_never_confirm(self):
        t = self.task
        for current, counter in [(39, (39, 50)), (80, (79, 50)), (80, (80, 49)), (80, (180, 50))]:
            t.wait_screen = Mock(return_value=counter)
            with self.assertRaises(RuntimeError):
                t.claim(current, 480, True)
        t.click.assert_not_called()

    def test_unconfirmed_charge_never_retried_or_counted(self):
        t = self.task
        t.begin_round = Mock()
        t.find_reward = Mock()
        t.finish_round = Mock()
        t.wait_screen = Mock(side_effect=[(205, 50), RuntimeError('refill or unknown dialog')])
        with self.assertRaises(RuntimeError):
            t.farm(Mock(), 205, 480, True)
        t.click.assert_called_once()
        t.finish_round.assert_not_called()
        self.assertEqual(t.info['Waveplates used'], 0)
        self.assertEqual(t.info['Pending Waveplates'], 80)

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
