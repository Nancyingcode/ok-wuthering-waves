import json
from itertools import count
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.combat.AndroidTeam import ORDER_KEY, TEAM_SLOTS, AndroidTeam, configured_team
from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidAutoCombatTask import ECHO, AndroidAutoCombatTask, CombatInputUnconfirmed, CombatStop, enemy_visible
from src.task.AndroidFarmEchoTask import AndroidFarmEchoTask, echo_direction
from tests.test_android_combat import AndroidCombatCase
from tests.test_android_daily import screenshot

SECOND_TEAM = AndroidTeam(('hiyuki', 'verina', 'suisui'), (1, 2, 3))


class TestAndroidFarmEcho(AndroidCombatCase):
    task_class = AndroidFarmEchoTask

    def setUp(self):
        super().setUp()
        self.task.config = dict(self.task.default_config)
        self.task.screenshot = Mock()
        self.task.click_box = Mock()

    def test_guide_requires_pin_on_matching_row(self):
        frame = screenshot('wanji_list.png')
        pin = self.task.guide_control(frame, 'boss_map_pin')
        self.assertEqual((pin.x, pin.y), (1073, 470))
        # Another row can still have an identical pin.
        frame[300:340, 1070:1110] = frame[467:507, 1070:1110]
        frame[467:507, 1070:1110] = 0
        self.assertIsNone(self.task.guide_control(frame, 'boss_map_pin'))
        self.assertIsNone(self.task.guide_control(screenshot('materials.png'), 'boss_map_pin'))

    def test_only_travel_to_wanji(self):
        frame = screenshot('wanji_travel.png')
        self.assertEqual(self.task.travel_button(frame).name, 'fast_travel')
        for y in (24, 93, 656):
            blocked = frame.copy()
            blocked[y:y + 35] = 0
            self.assertIsNone(self.task.travel_button(blocked))
        self.assertIsNone(self.task.travel_button(screenshot('nexus.png')))

    def test_travel_checks_arrival_before_movement(self):
        t = self.task
        t.get_task_by_class = Mock()
        spawn = self.world.copy()
        spawn[60:120, 70:160] = screenshot('wanji_spawn.png')[60:120, 70:160]
        t.next_frame.side_effect = [self.world, screenshot('daily.png'), screenshot('materials.png'),
                                    screenshot('wanji_list.png'), screenshot('wanji_travel.png'), self.world, spawn]
        t.travel()
        self.assertEqual([c.args[0].name for c in t.click_box.call_args_list],
                         ['materials_tab', 'boss_tab', 'boss_map_pin', 'fast_travel'])
        self.down.assert_not_called()

    def test_chest_is_never_an_absorb_button(self):
        frame = screenshot('combat_result.png')
        self.assertEqual(self.task.absorb_button(frame).name, 'absorb')
        frame[:, 800:] = 0
        self.assertIsNone(self.task.absorb_button(frame))
        self.assertIsNone(echo_direction(frame))

    def test_lower_reward_marker_confirms_drop_without_pickup(self):
        self.task.boss_fight = True
        frame = self.world.copy()
        frame[535:600, 625:690] = screenshot('combat_lower_drop.png')
        self.assertEqual(self.task.drops(frame), {'Boss reward appeared'})
        self.assertIsNone(self.task.absorb_button(frame))

    def boss_frame(self):
        frame = self.world.copy()
        bar = screenshot('combat_boss.png')
        h, w = bar.shape[:2]
        frame[35:35 + h, 442:442 + w] = bar
        return frame

    def test_enemy_returns_before_pickup(self):
        self.task.next_frame.return_value = self.boss_frame()
        with self.assertRaises(CombatStop):
            self.task.collect(Mock())
        self.task.click_box.assert_not_called()
        self.down.assert_not_called()

    def pickup_frames(self):
        clear = self.world.copy()
        clear[535:600, 625:690] = screenshot('combat_lower_drop.png')
        facets = screenshot('combat_echo2.png')
        h, w = facets.shape[:2]
        clear[251:251 + h, 444:444 + w] = facets
        glare = clear.copy()
        # The red edge of the shell and a gold reflection below it mimic a short HP bar and stagger gauge.
        glare[384:445, 800:1000] = 24
        glare[396:405, 900:913] = 215
        glare[418:426, 828:854] = (82, 97, 181)
        glare[428:431, 828:934] = (175, 220, 250)
        self.assertFalse(enemy_visible(glare))
        self.assertTrue(enemy_visible(glare, in_combat=True))
        prompt = clear.copy()
        prompt[275:342, 810:940] = screenshot('combat_result.png')[275:342, 810:940]
        return glare, clear, prompt

    def test_pickup_rechecks_gold_glare_before_moving_or_absorbing(self):
        t = self.setup_farm(mock_collect=False)
        glare, clear, prompt = self.pickup_frames()
        t.next_frame.side_effect = [glare, clear, prompt, prompt]
        t.move = Mock(side_effect=lambda *args: self.assertEqual(t.next_frame.call_count, 2))
        t.turn = Mock()
        t.click_box.side_effect = lambda *args, **kwargs: self.assertEqual(t.next_frame.call_count, 4)
        t.confirm_absorption = Mock(return_value=True)
        report = t.run()
        self.assertEqual(report['Echoes absorbed'], 1)
        t.move.assert_called_once()
        t.turn.assert_not_called()
        t.click_box.assert_called_once()
        self.assertEqual(t.click_box.call_args.args[0].name, 'absorb')
        self.down.assert_not_called()

    def test_pickup_stops_on_uncertain_glare_or_returning_enemy(self):
        glare, clear, prompt = self.pickup_frames()
        no_reward = clear.copy()
        no_reward[535:600, 625:690] = self.world[535:600, 625:690]
        no_echo = self.world.copy()
        no_echo[535:600, 625:690] = clear[535:600, 625:690]
        enemy = glare.copy()
        bar = screenshot('combat_offset_label.png')
        h, w = bar.shape[:2]
        enemy[158:158 + h, 525:525 + w] = bar
        self.assertFalse(enemy_visible(enemy))
        old = {'Boss reward appeared'}
        for reason, frames, previous in (
                ('old reward', [glare], old),
                ('persistent', [glare, glare], set()),
                ('missing reward', [glare, no_reward], set()),
                ('missing echo', [glare, no_echo], set()),
                ('missing HUD', [glare, None], set()),
                ('boss', [glare, self.boss_frame()], set()),
                ('short enemy bar', [enemy], set()),
                ('enemy on recheck', [glare, enemy], set()),
                ('prompt interrupted', [prompt, glare], set())):
            with self.subTest(reason=reason):
                t = self.task
                t.boss_fight = True
                t.previous_drops = previous
                t.next_frame = Mock(side_effect=frames)
                t.move = Mock()
                t.turn = Mock()
                with self.assertRaisesRegex(CombatStop, 'Enemy returned during pickup'):
                    t.collect(Mock())
                self.assertEqual(t.next_frame.call_count, len(frames))
                t.move.assert_not_called()
                t.turn.assert_not_called()
                t.click_box.assert_not_called()
                self.down.assert_not_called()

    def test_invalid_count_never_operates_device(self):
        for value in (0, 21, True, '3'):
            self.task.config['Repeat Farm Count'] = value
            with self.assertRaises(ValueError):
                self.task.run()
        self.task.next_frame.assert_not_called()
        self.down.assert_not_called()

    def test_unverified_order_or_visible_mismatch_stops_before_navigation(self):
        t = self.task
        t.get_task_by_class = Mock()
        t.config[TEAM_SLOTS[1]] = 'verina'
        with self.assertRaises(ValueError):
            t.run()
        with self.assertRaises(ValueError):
            t.run(team=AndroidTeam(order=(1, 2, 3)))
        t.next_frame.assert_not_called()
        t.next_frame.return_value = self.world
        with self.assertRaisesRegex(RuntimeError, 'visible team'):
            t.run(team=SECOND_TEAM)
        t.get_task_by_class.assert_not_called()
        t.click_box.assert_not_called()
        self.down.assert_not_called()
        self.assertEqual(t.lineup, AndroidTeam())
        t.screenshot.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_card_rechecks_second_team_after_first_retreat(self, hold):
        t = self.task
        self.assertEqual(configured_team(t.default_config), AndroidTeam())
        self.assertIn('verina', t.config_type[TEAM_SLOTS[1]]['options'])
        t.config.update({TEAM_SLOTS[1]: 'verina', ORDER_KEY: '1 → 2 → 3', 'Repeat Farm Count': 2})
        t.travel = Mock()
        t.approach = Mock()
        t.return_to_nexus = Mock()
        start = screenshot('combat_verina_upper.png')
        start[35:61, 442:846] = screenshot('combat_boss.png')
        active = screenshot('combat_verina_ready.png')
        prompt = screenshot('combat_result.png')
        end = active.copy()
        end[380:470, :1000] = prompt[380:470, :1000]
        t.loot_frame = Mock(side_effect=[prompt, prompt])
        t.ocr = Mock(return_value=[SimpleNamespace(name='万匣牢·朽躯')])
        # Both teams can hide slot 2. On the second trip the first switch
        # exposes Lucilla instead of Verina, so no attack may follow it.
        hidden = screenshot('combat_switched.png')
        hidden[35:61, 442:846] = screenshot('combat_boss.png')
        wrong = self.world.copy()
        wrong[248:310, 1140:1210] = hidden[156:218, 1140:1210]
        t.next_frame.side_effect = [start] * 3 + [active, end, end, active] + [hidden] * 3 + [wrong]
        with self.assertRaisesRegex(RuntimeError, 'visible team'):
            t.run()
        self.assertEqual([tap.args[3:] for tap in self.down.call_args_list], [(1173, 186), (1173, 278)])
        self.assertEqual(t.report['Boss defeats'], 1)
        self.assertEqual(t.report['Echoes absorbed'], 1)
        t.click_box.assert_called_once()
        self.assertEqual(t.click_box.call_args.args[0].name, 'absorb')
        t.return_to_nexus.assert_called_once()
        self.assertEqual(t.travel.call_count, 2)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_failed_switch_keeps_both_observation_windows(self, hold):
        t = self.task
        t.logger = Mock()
        enemy = self.boss_frame()
        enemy[677:684, 537:705] = 255
        hit = enemy.copy()
        hit[677:684, 688:705] = 0
        # The sixth sample invalidates the first five. Only three more
        # stable frames authorize the retry, even with a clear enemy bar.
        t.next_frame.side_effect = [enemy] * 5 + [hit] * 4 + [None, self.world] + [enemy] * 4
        taps = []
        self.down.side_effect = lambda *args: taps.append(t.next_frame.call_count) or 0
        with self.assertRaisesRegex(CombatInputUnconfirmed, 'Character switch unconfirmed'):
            t.change_character(MuMuTouch(self.executor), 1, 'hiyuki', 'suisui', float('inf'), False)
        self.assertEqual(taps, [0, 9])
        self.assertEqual(self.up.call_count, 2)
        self.assertEqual(t.next_frame.call_count, 15)
        self.assertNotIn('Warning', t.info)
        t.logger.warning.assert_called_once()
        message, = t.logger.warning.call_args.args
        events = json.loads(message[message.index('['):])
        self.assertEqual([e['event'] for e in events if e['event'] != 'sample'],
                         ['tap', 'down', 'up_context_exit', 'retry', 'tap', 'down', 'up_context_exit',
                          'attempt_limit', 'exit'])
        samples = [e for e in events if e['event'] == 'sample']
        self.assertEqual([e['stable'] for e in samples[5:10]], [0, 1, 2, 3, 0])
        self.assertTrue(samples[5]['hit'])
        self.assertEqual(samples[9]['layout'], 'no_frame')
        self.assertFalse(samples[10]['target'])
        self.assertEqual(samples[-1]['current'], 'hiyuki')
        self.assertGreaterEqual(samples[-1]['rows'][1]['suisui'], 0.76)
        self.assertIsNone(samples[-1]['blocked'])
        self.assertEqual(events[-1]['outcome'], 'CombatInputUnconfirmed')

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_switch_diagnostics_stay_silent_on_success_and_preserve_stop(self, hold):
        t = self.task
        t.logger = Mock()
        switched = self.world.copy()
        switched[248:310, 1140:1210] = screenshot('combat_switched.png')[156:218, 1140:1210]
        stop = CombatStop('Low HP', 'Red health bar')
        t.next_frame.side_effect = [switched, stop]
        touch = MuMuTouch(self.executor)
        t.change_character(touch, 1, 'hiyuki', 'suisui', 90, False)
        t.logger.warning.assert_not_called()
        t.logger.warning.side_effect = OSError('log unavailable')
        with self.assertRaises(CombatStop) as caught:
            t.change_character(touch, 0, 'suisui', 'lucilla', 90, False)
        self.assertIs(caught.exception, stop)
        t.logger.warning.assert_called_once()
        self.assertEqual(self.down.call_count, 2)
        self.assertEqual(self.up.call_count, 2)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_existing_drop_cannot_confirm_wanji_defeat(self, hold):
        t = self.task
        t.approach = Mock()
        t.return_to_nexus = Mock()
        t.log_warning = Mock()
        t.collect = Mock()
        start = self.boss_frame()
        end = self.world.copy()
        end[248:310, 1140:1210] = screenshot('combat_switched.png')[156:218, 1140:1210]
        for frame in (start, end):
            frame[380:470, :1000] = screenshot('combat_result.png')[380:470, :1000]

        def travel():
            t.next_frame.return_value = start

        def switch(*args):
            t.next_frame.return_value = end
            return 0

        t.travel = travel
        self.down.side_effect = switch
        with patch('src.task.AndroidAutoCombatTask.monotonic', side_effect=count(step=0.25)):
            report = t.run()
        self.assertEqual(report['Combat result'], 'Disengaged')
        self.assertEqual(report['Boss defeats'], 0)
        self.assertEqual(t.return_to_nexus.call_count, 2)
        t.collect.assert_not_called()

    def test_wait_for_respawn_then_stop_on_aggro(self):
        spawn = self.world.copy()
        spawn[165:265, 565:705] = screenshot('wanji_spawn.png')[165:265, 565:705]
        self.task.next_frame.side_effect = [self.world, spawn, self.world, spawn, spawn, self.boss_frame()]
        self.task.move = Mock()
        self.task.approach(Mock())
        self.assertEqual(self.task.next_frame.call_count, 6)
        self.task.move.assert_called_once()

    def test_stuck_approach_is_bounded(self):
        spawn = screenshot('wanji_spawn.png')
        self.task.combat_frame = Mock(return_value=spawn)
        self.task.move = Mock()
        with self.assertRaisesRegex(CombatStop, 'Movement blocked'):
            self.task.approach(Mock())
        self.assertEqual(self.task.move.call_count, 2)

    def test_turn_to_reacquire_without_further_walking(self):
        spawn = screenshot('wanji_spawn.png')
        t = self.task
        t.combat_frame = Mock(side_effect=[spawn, spawn] + [self.world, spawn] * 3 + [self.boss_frame()])
        t.move = Mock()
        t.turn = Mock()
        t.approach(Mock())
        t.turn.assert_called_once()
        self.assertEqual(t.move.call_count, 6)

    @patch.object(AndroidAutoCombatTask, 'use_button', side_effect=CombatInputUnconfirmed('feedback'))
    def test_missed_input_ends_chain_without_counting_or_replaying(self, send):
        t = self.task
        t.log_info = Mock()
        t.skipped_inputs = 0
        boss = self.boss_frame()
        active, _ = t.team(boss)
        t.next_frame.return_value = boss
        for _ in range(2):
            self.assertFalse(t.use_button(Mock(), ECHO, active, before=boss, deadline=float('inf')))
        with self.assertRaises(CombatInputUnconfirmed):
            t.use_button(Mock(), ECHO, active, before=boss, deadline=float('inf'))
        self.assertEqual(send.call_count, 3)
        self.assertEqual(t.next_frame.call_count, 4)
        self.assertNotIn('Confirmed combat inputs', t.info)

    @patch.object(AndroidAutoCombatTask, 'use_button', side_effect=CombatInputUnconfirmed('feedback'))
    def test_missed_input_cannot_continue_on_lost_target_or_in_transformation(self, send):
        t = self.task
        t.skipped_inputs = 0
        boss = self.boss_frame()
        active, _ = t.team(boss)
        t.next_frame.side_effect = [boss, self.world]
        with self.assertRaises(CombatInputUnconfirmed):
            t.use_button(Mock(), ECHO, active, before=boss, deadline=float('inf'))
        with self.assertRaises(CombatInputUnconfirmed):
            t.use_button(Mock(), ECHO, active, heavy=True)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(t.skipped_inputs, 0)

    def test_search_moves_towards_echo_and_only_taps_stable_prompt(self):
        echo = self.world.copy()
        facets = screenshot('combat_echo2.png')
        h, w = facets.shape[:2]
        echo[251:251 + h, 444:444 + w] = facets
        prompt = screenshot('combat_result.png')
        t = self.task
        t.loot_frame = Mock(side_effect=[echo, prompt, self.world, prompt, prompt])
        t.move = Mock()
        t.confirm_absorption = Mock(return_value=True)
        self.assertIsNotNone(echo_direction(echo))
        self.assertTrue(t.collect(Mock()))
        t.move.assert_called_once()
        t.click_box.assert_called_once()
        self.assertEqual(t.click_box.call_args.args[0].name, 'absorb')

    def test_right_edge_echo_turns_camera_right_before_walking(self):
        frame = self.world.copy()
        frame[95:385, 940:1260] = screenshot('wanji_right.png')
        prompt = screenshot('combat_result.png')
        t = self.task
        t.loot_frame = Mock(side_effect=[frame, prompt, prompt])
        t.turn = Mock()
        t.move = Mock()
        t.confirm_absorption = Mock(return_value=True)
        self.assertTrue(t.collect(Mock()))
        self.assertGreater(t.turn.call_args.args[1], 0)
        t.move.assert_not_called()

    def test_disappearing_prompt_alone_is_not_a_receipt(self):
        t = self.task
        t.next_frame.return_value = self.world
        t.ocr = Mock(return_value=[])
        with self.assertRaisesRegex(CombatStop, 'Absorption unconfirmed'):
            t.confirm_absorption()
        t.click_box.assert_not_called()

    def setup_farm(self, *, mock_collect=True):
        t = self.task
        t.travel = Mock()
        t.approach = Mock()
        t.return_to_nexus = Mock()

        def win(touch, practice):
            t.boss_fight = True
            raise CombatStop('Victory', 'Boss reward appeared')

        t.fight = Mock(side_effect=win)
        if mock_collect:
            t.collect = Mock(side_effect=[True, False])
        return t

    def test_count_defeats_separately_from_drops_and_reset(self):
        t = self.setup_farm()
        t.config['Repeat Farm Count'] = 2
        report = t.run()
        self.assertEqual(report['Boss defeats'], 2)
        self.assertEqual(report['Echoes absorbed'], 1)
        self.assertEqual(report['No Echo found'], 1)
        self.assertEqual(t.return_to_nexus.call_count, 2)
        self.assertEqual(t.travel.call_count, 2)
        t.travel.side_effect = CombatStop('Disconnected', 'Connection error dialog')
        report = t.run()
        self.assertEqual(report['Boss defeats'], 0)
        self.assertEqual(report['Combat result'], 'Disconnected')
        self.assertEqual(t.return_to_nexus.call_count, 2)

    def test_explicit_team_covers_navigation_pickup_and_retreat_without_writing_card(self):
        t = self.setup_farm(mock_collect=False)
        t.config.update({'Use Liberation': False, TEAM_SLOTS[1]: 'bad', 'Repeat Farm Count': 3})
        saved = dict(t.config)
        frame = screenshot('combat_verina_upper.png')
        turned = frame.copy()
        turned[380:545, 290:500] = self.world[380:545, 290:500]
        t.next_frame.side_effect = [frame, turned] * 7
        t.turn = Mock()
        t.move = Mock()

        def verify_team(*args):
            self.assertTrue(t.ready(frame))
            self.assertEqual(t.lineup, SECOND_TEAM)
            self.assertEqual(t.config, saved)
            self.assertEqual(t.combat_seconds, 120)

        for step in (t.travel, t.approach, t.return_to_nexus):
            step.side_effect = verify_team
        report = t.run(count=1, team=SECOND_TEAM)
        self.assertEqual(report['No Echo found'], 1)
        self.assertEqual(report['Combat result'], 'Victory')
        t.click_box.assert_not_called()
        t.return_to_nexus.assert_called_once()
        self.assertEqual(t.config, saved)
        self.assertEqual(t.lineup, AndroidTeam())
        with self.assertRaises(ValueError):
            t.run()
        t.travel.assert_called_once()

    def test_retreat_and_retry_limit_does_not_count_defeats(self):
        t = self.setup_farm()
        t.fight.side_effect = [CombatInputUnconfirmed('charge'), CombatStop('Disengaged', 'lost')]
        t.log_warning = Mock()
        report = t.run()
        self.assertEqual(report['Failed attempts'], 2)
        self.assertEqual(report['Boss defeats'], 0)
        self.assertEqual(t.return_to_nexus.call_count, 2)
        t.collect.assert_not_called()

    def test_uncertain_pickup_never_restarts_or_recounts(self):
        t = self.setup_farm(mock_collect=False)
        t.config['Repeat Farm Count'] = 2
        t.loot_frame = Mock(return_value=screenshot('combat_result.png'))
        t.next_frame.return_value = self.world
        t.ocr = Mock(return_value=[])
        report = t.run()
        self.assertEqual(report['Boss defeats'], 1)
        self.assertEqual(report['Echoes absorbed'], 0)
        self.assertEqual(report['End reason'], 'Absorption unconfirmed')
        t.click_box.assert_called_once()
        self.assertEqual(t.click_box.call_args.args[0].name, 'absorb')
        t.fight.assert_called_once()
        t.return_to_nexus.assert_not_called()

    def test_no_pickup_on_unrelated_settlement_or_death(self):
        for outcome, reason in (('Victory', 'Victory banner'), ('Death', 'Unconscious')):
            t = self.setup_farm()
            t.fight.side_effect = CombatStop(outcome, reason)
            self.assertEqual(t.run()['Boss defeats'], 0)
            t.collect.assert_not_called()
            t.return_to_nexus.assert_not_called()

    def test_low_hp_retreats_once_without_restarting(self):
        t = self.setup_farm()
        t.log_warning = Mock()
        t.fight.side_effect = CombatStop('Low HP', 'Red health bar')
        self.assertEqual(t.run()['Combat result'], 'Low HP')
        t.return_to_nexus.assert_called_once()
        t.fight.assert_called_once()
        t.collect.assert_not_called()

    def test_retreat_does_not_click_revive(self):
        self.task.next_frame.return_value = screenshot('unconscious.png')
        with self.assertRaisesRegex(CombatStop, 'Unconscious'):
            self.task.return_to_nexus()
        self.task.click_box.assert_not_called()

    def test_retreat_with_terminal_obscured_requires_combat_controls(self):
        hidden = self.world.copy()
        hidden[:80, 1160:] = 0
        hidden[580:690, 1080:1200] = screenshot('world.png')[580:690, 1080:1200]
        self.assertIsNone(self.task.page(hidden))
        self.task.next_frame.return_value = hidden
        self.task.travel_to_nexus = Mock()
        self.task.return_to_nexus()
        self.task.travel_to_nexus.assert_called_once()
        hidden[470:550, 1100:1180] = 0
        with self.assertRaisesRegex(CombatStop, 'Cannot confirm retreat'):
            self.task.return_to_nexus()
        self.task.travel_to_nexus.assert_called_once()
