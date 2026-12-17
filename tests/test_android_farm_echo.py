import json
from itertools import count
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from src.combat.AndroidTeam import ORDER_KEY, TEAM_SLOTS, AndroidTeam, configured_team
from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidAutoCombatTask import (ECHO, AndroidAutoCombatTask, CombatInputUnconfirmed, CombatStop,
                                            echo_highlights, enemy_visible)
from src.task.AndroidFarmEchoTask import AndroidFarmEchoTask, PickupLayoutUnconfirmed, echo_direction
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

    def victory_task(self):
        t = self.task
        t.reset_encounter()
        t.logger = Mock()
        t.boss_fight = True
        t.engaged_at = 1
        return t

    def loss_trace(self, frames):
        t = self.task
        t.next_frame = Mock(side_effect=frames)
        # End the window after the specified observations, without letting
        # the clock silently supply extra copies of a potential winning frame.
        with patch('src.task.AndroidAutoCombatTask.monotonic', return_value=0) as clock:
            def advance(seconds):
                clock.return_value = 8 if t.next_frame.call_count == len(frames) else clock.return_value + seconds

            t.sleep = Mock(side_effect=advance)
            with self.assertRaisesRegex(CombatStop, 'Target lost without victory evidence') as stop:
                t.action_frame('hiyuki', 120, False)
        self.assertEqual(stop.exception.outcome, 'Disengaged')
        self.assertEqual(t.next_frame.call_count, len(frames))
        t.logger.warning.assert_called_once()
        message, = t.logger.warning.call_args.args
        self.assertTrue(message.startswith('Wanji victory evidence '))
        return json.loads(message.removeprefix('Wanji victory evidence '))

    def overlay(self, base, name, x, y):
        frame = base.copy()
        crop = screenshot('combat_' + name + '.png')
        h, w = crop.shape[:2]
        frame[y:y + h, x:x + w] = crop
        return frame

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_wanji_liberation_observations_never_arm_missing_baseline(self, hold):
        t = self.victory_task()
        t.last_frame = self.boss_frame()
        low = self.overlay(self.overlay(self.world, 'boss_sliver', 442, 35), 'objective', 30, 299)
        t.next_frame.side_effect = [None, low, self.world]
        with patch('src.task.AndroidAutoCombatTask.monotonic', return_value=0):
            t.cast_liberation(MuMuTouch(self.executor), 'hiyuki', 120, finisher=False)
        self.assertIsNone(t.last_boss_highlights)
        self.assertIsNone(t.liberation_highlights)
        self.assertEqual(t.next_frame.call_count, 3)
        _, _, prompt = self.pickup_frames()
        prompt[535:600, 625:690] = self.world[535:600, 625:690]
        trace = self.loss_trace([prompt] * 3)
        before, missing, late, after, confirmed, window, *lost = trace['events']
        self.assertEqual(trace['last_cast'], before)
        self.assertEqual(before['event'], 'liberation_before')
        self.assertTrue(before['boss'])
        self.assertFalse(missing['ready'])
        self.assertTrue(late['boss'])
        self.assertGreater(late['objective'], 450)
        self.assertLess(late['hp_red_fraction'], 0.2)
        self.assertFalse(after['boss'])
        self.assertEqual(confirmed['event'], 'liberation_confirmed')
        self.assertEqual(window['budget_ms'], 8000)
        self.assertTrue(all(e['baseline'] is None for e in trace['events']))
        self.assertTrue(all(e['absorb'] and e['marker'] == 'absent' and e['triple'] is None for e in lost))
        self.assertGreater(lost[-1]['raw3'], 1150)
        self.down.assert_called_once()
        self.up.assert_called_once()
        t.click_box.assert_not_called()

    def test_wanji_baseline_replacement_and_clear_are_attempt_local(self):
        t = self.victory_task()
        low = self.overlay(self.overlay(self.world, 'boss_sliver', 442, 35), 'objective', 30, 299)
        old = self.overlay(low, 'echo2', 444, 251)
        t.next_frame.side_effect = [low, old, self.boss_frame()]
        for _ in range(3):
            self.assertIsNotNone(t.action_frame('hiyuki', float('inf'), False))
        self.assertIsNone(t.last_boss_highlights)
        trace = self.loss_trace([self.world])
        first, replaced, cleared = [e for e in trace['events'] if e['event'] == 'target']
        self.assertEqual([e['change'] for e in (first, replaced, cleared)], ['set', 'replace', 'clear'])
        self.assertFalse(first['had_baseline'])
        self.assertGreater(replaced['baseline'], first['baseline'])
        self.assertTrue(cleared['had_baseline'])
        self.assertIsNone(cleared['baseline'])
        self.assertEqual(trace['last_change'], cleared)
        self.assertEqual(cleared['window'], 3)
        self.victory_task()
        trace = self.loss_trace([self.world])
        self.assertIsNone(trace['last_change'])
        self.assertEqual([e['event'] for e in trace['events']], ['window', 'lost'])
        self.down.assert_not_called()

    def test_wanji_raw_overlap_never_bridges_old_pixels_or_interrupted_evidence(self):
        t = self.victory_task()
        echo = self.overlay(self.world, 'echo2', 444, 251)
        tracked = self.overlay(self.overlay(echo, 'boss_sliver', 442, 35), 'objective', 30, 299)
        t.next_frame.return_value = tracked
        t.action_frame('hiyuki', float('inf'), False)
        objective = self.overlay(echo, 'objective', 30, 299)
        trace = self.loss_trace([echo, echo, echo, objective, echo, None, echo])
        lost = [e for e in trace['events'] if e['event'] == 'lost']
        self.assertGreater(lost[2]['raw3'], 1150)
        self.assertEqual(lost[2]['triple'], 0)
        self.assertFalse(lost[3]['cleared'])
        self.assertIsNone(lost[4]['triple'])
        self.assertIsNone(lost[5]['raw3'])
        self.assertIsNone(lost[5]['triple'])
        self.down.assert_not_called()

    def test_wanji_marker_trace_preserves_source_and_consecutive_frames(self):
        t = self.victory_task()
        _, marker, _ = self.pickup_frames()
        covered = self.overlay(self.world, 'covered_reward', 816, 260)
        t.previous_drops = {'Boss reward appeared'}
        trace = self.loss_trace([marker, covered])
        self.assertEqual(trace['previous_drops'], ['Boss reward appeared'])
        direct, restored = trace['events'][-2:]
        self.assertEqual((direct['marker'], restored['marker']), ('direct', 'restored'))
        for hit in (direct, restored):
            self.assertGreaterEqual(hit['marker_score'], 0.76)
        self.assertFalse(direct['new_drop'] or restored['new_drop'])
        self.victory_task()
        enemy = self.overlay(self.world, 'distant_track', 718, 233)
        trace = self.loss_trace([marker, enemy, covered])
        self.assertEqual([e['event'] for e in trace['events']], ['window', 'lost', 'target', 'lost'])
        self.assertFalse(trace['events'][2]['boss'])
        self.victory_task()
        t.next_frame = Mock(side_effect=[marker, covered])
        t.logger.info.side_effect = OSError('log unavailable')
        with self.assertRaisesRegex(CombatStop, 'Boss reward appeared') as stop:
            t.action_frame('hiyuki', float('inf'), False)
        self.assertEqual(stop.exception.outcome, 'Victory')
        t.logger.warning.assert_not_called()
        self.down.assert_not_called()

    def test_wanji_ultra_reward_pair_after_liberation(self):
        # Two different cloud frames at the left arrow, not the preceding
        # liberation samples. Neither frame has a low-HP baseline.
        frames = [self.overlay(self.world, f'wanji_ultra_{i}', 216, 314) for i in (1, 2)]
        t = self.victory_task()
        self.assertFalse(np.array_equal(*frames))
        self.loss_trace(frames[:1])
        t.logger.info.assert_not_called()

        self.victory_task()
        t.previous_drops, _ = t.combat_drops(frames[0])
        trace = self.loss_trace(frames)
        self.assertEqual(trace['previous_drops'], ['Boss reward appeared'])
        self.assertFalse(any(e.get('new_drop') for e in trace['events']))
        t.logger.info.assert_not_called()

        self.victory_task()
        t.next_frame = Mock(side_effect=frames)
        with self.assertRaisesRegex(CombatStop, 'Boss reward appeared') as stop:
            t.action_frame('hiyuki', float('inf'), False)
        self.assertEqual(stop.exception.outcome, 'Victory')
        self.assertEqual(t.next_frame.call_count, 2)
        self.assertIsNone(t.last_boss_highlights)
        t.logger.info.assert_called_once()
        message, = t.logger.info.call_args.args
        pair = json.loads(message.removeprefix('Wanji reward confirmed '))['frames']
        self.assertEqual(len(pair), 2)
        for hit, expected in zip(pair, (0.8792, 0.8696)):
            self.assertEqual(hit['marker'], 'direct')
            self.assertEqual((hit['marker_x'], hit['marker_y']), (240, 325))
            self.assertAlmostEqual(hit['marker_score'], expected, delta=0.001)
        self.down.assert_not_called()
        t.click_box.assert_not_called()

    def tinted_reward(self, x=385):
        # Keep the real chest and tint just the rim to reproduce a colour
        # miss without storing a player's full cloud screenshot.
        frame = self.world.copy()
        chest = screenshot('combat_lower_drop.png')[18:43, 19:44]
        patch = frame[262:287, x:x + 25]
        patch[:] = chest * 0.2 + np.array([255, 140, 80]) * 0.8
        patch[2:-2, 2:-2] = chest[2:-2, 2:-2]
        return frame

    def test_wanji_local_marker_needs_both_matches_and_cannot_authorize_pickup(self):
        t = self.victory_task()
        frame = self.tinted_reward()
        self.assertFalse(t.drops(frame))
        generic = AndroidAutoCombatTask(self.executor, None)
        generic.boss_fight = True
        self.assertEqual(generic.combat_drops(frame), (set(), None))
        with patch('src.task.AndroidFarmEchoTask.echo_direction', return_value=(0, 1)):
            self.assertFalse(t.new_reward_with_echo(frame))
        observed = {}
        self.assertEqual(t.combat_drops(frame, observation=observed), ({'Boss reward appeared'}, (385, 262)))
        self.assertEqual(observed['marker'], 'local')
        self.assertGreaterEqual(observed['gray_score'], 0.76)
        self.assertGreaterEqual(observed['core_score'], 0.78)

        # Intact core with no rim, then a convincing grayscale icon with
        # displaced colour detail. Neither may establish a reward.
        core = frame[264:285, 387:408].copy()
        frame[262:287, 385:410] = 0
        frame[264:285, 387:408] = core
        self.assertFalse(t.combat_drops(frame)[0])
        chest = self.features.get_feature_by_name(frame, 'boss_drop').mat
        frame[262:287, 385:410] = chest
        frame[262:287, 385:410, 0] = np.roll(chest[:, :, 0], 3, axis=0)
        observed = {}
        self.assertFalse(t.combat_drops(frame, observation=observed)[0])
        self.assertGreaterEqual(observed['gray_score'], 0.76)
        self.assertEqual(observed['marker'], 'absent')
        t.boss_fight = False
        self.assertFalse(t.combat_drops(self.tinted_reward())[0])

    def test_wanji_local_marker_requires_consecutive_stationary_frames(self):
        t = self.victory_task()
        first, moved = self.tinted_reward(), self.tinted_reward(386)
        _, direct, _ = self.pickup_frames()
        trace = self.loss_trace([first, None, first, self.boss_frame(), first, moved, direct, first])
        self.assertEqual(trace['events'][-1]['marker'], 'local')
        self.assertTrue(trace['events'][-1]['new_drop'])
        for tracing in (True, False):
            self.victory_task()
            if not tracing:
                t._victory_trace = None
            t.next_frame = Mock(side_effect=[first, moved, moved.copy()])
            with self.assertRaisesRegex(CombatStop, 'Boss reward appeared') as stop:
                t.action_frame('hiyuki', float('inf'), False)
            self.assertEqual(stop.exception.outcome, 'Victory')
            self.assertEqual(t.next_frame.call_count, 3)
        self.down.assert_not_called()
        t.click_box.assert_not_called()

    def test_wanji_local_marker_at_entry_blocks_all_reward_sources(self):
        t = self.victory_task()
        start = self.boss_frame()
        local = self.tinted_reward()
        start[262:287, 385:410] = local[262:287, 385:410]
        self.assertFalse(t.drops(start))
        t.reset_encounter()
        t.prepare_touch = Mock(return_value=start)
        t.next_frame = Mock(return_value=start)
        t.prepare_first_switch = Mock(side_effect=CombatStop('Unknown', 'Stop after entry'))
        with self.assertRaisesRegex(CombatStop, 'Stop after entry'):
            t._fight(Mock(), False, False)
        self.assertEqual(t.previous_drops, {'Boss reward appeared'})
        _, direct, _ = self.pickup_frames()
        covered = self.overlay(self.world, 'covered_reward', 816, 260)
        trace = self.loss_trace([local, local, direct, covered])
        lost = [e for e in trace['events'] if e['event'] == 'lost']
        self.assertEqual([e['marker'] for e in lost], ['local', 'local', 'direct', 'restored'])
        self.assertFalse(any(e['new_drop'] for e in lost))
        self.down.assert_not_called()
        t.click_box.assert_not_called()

    def test_wanji_exact_overlap_threshold_and_cutoff(self):
        t = self.victory_task()
        echo = self.overlay(self.world, 'echo2', 444, 251)
        remaining = echo_highlights(echo)
        pixels = np.flatnonzero(remaining)
        self.assertGreater(len(pixels), 1150)
        remaining.flat[pixels[:1150]] = False
        t.last_boss_highlights = remaining
        trace = self.loss_trace([echo] * 3)
        self.assertEqual(trace['events'][-1]['triple'], 1150)
        remaining.flat[pixels[1150]] = False
        t.next_frame = Mock(side_effect=[echo] * 3)
        t.sleep = Mock()
        with self.assertRaisesRegex(CombatStop, 'Echo appeared') as stop:
            t.action_frame('hiyuki', float('inf'), False)
        self.assertEqual(stop.exception.outcome, 'Victory')
        t.logger.warning.assert_called_once()

        self.victory_task()
        t.last_boss_highlights = remaining
        t.next_frame = Mock(side_effect=[echo] * 3)
        with patch('src.task.AndroidAutoCombatTask.monotonic', side_effect=[0, 0, 1, 2, 3, 4, 8, 8]):
            with self.assertRaisesRegex(CombatStop, 'Target lost'):
                t.action_frame('hiyuki', 120, False)
        message, = t.logger.warning.call_args.args
        self.assertEqual(json.loads(message.removeprefix('Wanji victory evidence '))['events'][-1]['event'], 'cutoff')
        self.down.assert_not_called()

    def test_wanji_trace_failure_preserves_stop_and_does_not_touch_other_modes(self):
        t = self.victory_task()
        t.logger.warning.side_effect = OSError('log unavailable')
        t.next_frame.return_value = self.world
        with patch('src.task.AndroidAutoCombatTask.monotonic', side_effect=[0, 0, 1, 8, 8]):
            with self.assertRaisesRegex(CombatStop, 'Target lost') as stop:
                t.action_frame('hiyuki', 120, False)
        self.assertEqual(stop.exception.outcome, 'Disengaged')
        t.logger.warning.assert_called_once()
        self.assertNotIn('Warning', t.info)
        self.assertIsNone(AndroidAutoCombatTask(self.executor, None)._victory_trace)
        self.down.assert_not_called()
        t.click_box.assert_not_called()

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

    def setup_farm(self, *, mock_collect=True, mock_retreat=True):
        t = self.task
        t.travel = Mock()
        t.approach = Mock()
        if mock_retreat:
            t.return_to_nexus = Mock()

        def win(touch, practice):
            t.boss_fight = True
            raise CombatStop('Victory', 'Boss reward appeared')

        t.fight = Mock(side_effect=win)
        if mock_collect:
            t.collect = Mock(side_effect=[True, False])
        return t

    def faded_prompt(self, team=SECOND_TEAM):
        # Reproduce bright edges on two independent real faces without
        # retaining the account's original full-screen capture.
        prompt = self.pickup_frames()[2]
        hud = screenshot('combat_verina_upper.png' if team == SECOND_TEAM else 'world.png')
        prompt[150:325, 1100:] = hud[150:325, 1100:]
        prompt[660:700, 490:785] = hud[660:700, 490:785]
        prompt[:160, :205] = screenshot('wanji_spawn.png')[:160, :205]
        gold = (145, 215, 249)
        prompt[258:302, 1135:1143] = gold
        if team == SECOND_TEAM:
            prompt[166:210, 1130:1136] = prompt[166:210, 1165:1171] = gold
        else:
            prompt[166:210, 1136:1144] = gold
        return prompt

    def test_pickup_only_face_match_and_normal_return_with_hidden_minimap(self):
        t = self.setup_farm(mock_collect=False, mock_retreat=False)
        t.ocr = Mock(return_value=[SimpleNamespace(name='万匣牢·朽躯')])
        for team in (AndroidTeam(), SECOND_TEAM):
            with self.subTest(team=team):
                prompt = self.faded_prompt(team)
                home = screenshot('combat_verina_upper.png' if team == SECOND_TEAM else 'world.png')
                with t.use_team(team):
                    self.assertFalse(t.ready(prompt))
                    self.assertFalse(t.pickup_team(prompt))
                    self.assertTrue(t.ready(home))
                    self.assertFalse(t.wanji_marker(home))
                t.click = Mock()
                t.click_box.reset_mock()
                t.next_frame.side_effect = [prompt, prompt.copy(), home, home, screenshot('combat_map.png'),
                                            screenshot('nexus.png'), home]
                report = t.run(team=team)
                self.assertEqual(report['Echoes absorbed'], 1)
                self.assertEqual(report['Combat result'], 'Victory')
                self.assertEqual(report['Retreat'], 'Returned to Resonance Nexus')
                t.click.assert_called_once_with(126, 93, after_sleep=1)
                self.assertEqual([c.args[0].name for c in t.click_box.call_args_list],
                                 ['absorb', 'map_nexus', 'fast_travel'])
                self.assertIsNone(t._pickup_touch)

    def test_invalid_reserves_on_either_frame_never_authorize_absorption(self):
        t = self.setup_farm(mock_collect=False)
        prompt = self.faded_prompt()
        duplicate = prompt.copy()
        duplicate[258:302, 1125:1205] = duplicate[166:210, 1125:1205]
        empty = prompt.copy()
        empty[306:310, 1121:1204] = 0
        obscured = prompt.copy()
        obscured[269:291, 1146:1167] = 0
        face_only = prompt.copy()
        face_only[166:210, 1125:1205] = 0
        face_only[177:199, 1140:1161] = prompt[177:199, 1140:1161]
        ambiguous = prompt.copy()
        lucilla = self.features.get_feature_by_name(prompt, 'team_lucilla')
        ambiguous[177:199, 1172:1193] = lucilla.mat[11:33, 10:31]
        for name, bad in (('duplicate', duplicate), ('no HP', empty), ('obscured', obscured),
                          ('face alone', face_only), ('two faces in one row', ambiguous)):
            for frames in ([bad], [prompt, bad]):
                with self.subTest(case=name, sample=len(frames)):
                    t.next_frame = Mock(side_effect=frames)
                    with self.assertRaises(PickupLayoutUnconfirmed):
                        t.run(count=2, team=SECOND_TEAM)
                    self.assertEqual(t.next_frame.call_count, len(frames))
                    self.assertEqual(t.report['Boss defeats'], 1)
                    self.assertEqual(t.report['Echoes absorbed'], 0)
                    t.click_box.assert_not_called()
                    self.down.assert_not_called()

    def test_wrong_faded_team_never_authorizes_pickup_or_retreat(self):
        t = self.setup_farm(mock_collect=False, mock_retreat=False)
        t.click = Mock()
        t.next_frame.return_value = self.faded_prompt(AndroidTeam())
        with self.assertRaisesRegex(RuntimeError, 'visible team'):
            t.run(team=SECOND_TEAM)
        t.click.assert_not_called()
        t.click_box.assert_not_called()

    def test_faded_prompt_requires_fresh_reward_on_both_frames(self):
        t = self.setup_farm(mock_collect=False)
        prompt = self.faded_prompt()
        missing = prompt.copy()
        missing[535:600, 625:690] = self.world[535:600, 625:690]
        for frames in ([missing], [prompt, missing]):
            t.next_frame.side_effect = frames
            self.assertEqual(t.run(team=SECOND_TEAM)['End reason'], 'New pickup reward unconfirmed')
        t.next_frame.side_effect = [prompt, prompt.copy()]
        with patch('src.task.AndroidFarmEchoTask.monotonic', side_effect=[0, 84]):
            self.assertEqual(t.run(team=SECOND_TEAM)['End reason'], 'Absorb prompt expired')
        t.next_frame.side_effect = [prompt]
        t.fight.side_effect = self.win_with_old_marker
        self.assertEqual(t.run(team=SECOND_TEAM)['End reason'], 'Pre-existing drop during pickup')
        t.click_box.assert_not_called()
        t.return_to_nexus.assert_not_called()

    def win_with_old_marker(self, touch, practice):
        self.task.boss_fight = True
        self.task.previous_drops.add('Boss reward appeared')
        raise CombatStop('Victory', 'Echo appeared')

    def test_changed_target_or_contacts_block_absorb_and_map(self):
        t = self.setup_farm(mock_collect=False, mock_retreat=False)
        prompt = self.faded_prompt()
        blocked = prompt.copy()
        blocked[166:210, 1125:1205] = 0
        t.click = Mock()
        for phase, first in (('absorb', prompt), ('retreat', blocked)):
            for fault in ('target', 'handle', 'contact'):
                with self.subTest(phase=phase, fault=fault):
                    self.ipc.connect_id = 42
                    self.manager.verify_target.side_effect = None

                    def frames():
                        yield first
                        if fault == 'target':
                            self.manager.verify_target.side_effect = RuntimeError('wrong target')
                        elif fault == 'handle':
                            self.ipc.connect_id = 43
                        else:
                            t._pickup_touch.active.add(1)
                        yield prompt

                    t.next_frame.side_effect = frames()
                    if phase == 'retreat':
                        with self.assertRaises(PickupLayoutUnconfirmed):
                            t.run(team=SECOND_TEAM)
                        self.assertIn('Unconfirmed', t.report['Retreat'])
                    elif fault == 'contact':
                        self.assertIn('Active contact', t.run(team=SECOND_TEAM)['End reason'])
                    else:
                        with self.assertRaisesRegex(RuntimeError, 'wrong target|connection changed'):
                            t.run(team=SECOND_TEAM)
                    t.click.assert_not_called()
                    t.click_box.assert_not_called()
                    self.assertIsNone(t._pickup_touch)

    def test_pre_tap_layout_failure_retreats_once_preserving_error(self):
        t = self.setup_farm(mock_collect=False, mock_retreat=False)
        prompt = self.faded_prompt()
        blocked = prompt.copy()
        blocked[166:210, 1125:1205] = 0
        blocked[306:310, 1121:1204] = 0
        t.next_frame.side_effect = [prompt, blocked, blocked, screenshot('combat_map.png'),
                                    screenshot('nexus.png'), screenshot('combat_verina_upper.png')]
        t.click = Mock()
        with self.assertRaises(PickupLayoutUnconfirmed) as caught:
            t.run(count=2, team=SECOND_TEAM)
        self.assertEqual(t.report['End reason'], str(caught.exception))
        self.assertEqual(t.report['Retreat'], 'Returned to Resonance Nexus')
        self.assertEqual(t.report['Combat result'], 'Unknown')
        self.assertEqual(t.report['Echoes absorbed'], 0)
        t.travel.assert_called_once()
        t.fight.assert_called_once()
        t.click.assert_called_once_with(126, 93, after_sleep=1)
        self.assertEqual([c.args[0].name for c in t.click_box.call_args_list], ['map_nexus', 'fast_travel'])
        self.down.assert_not_called()

    def test_independent_retreat_rejects_unproven_world_and_controls(self):
        t = self.setup_farm(mock_collect=False, mock_retreat=False)
        blocked = self.faded_prompt()
        blocked[166:210, 1125:1205] = 0
        elsewhere = blocked.copy()
        elsewhere[:160, :205] = 0
        timed = blocked.copy()
        timed[80:125, 550:750] = screenshot('domain_wave.png')[80:125, 550:750]
        covered = blocked.copy()
        covered[470:550, 1100:1180] = 0
        t.click = Mock()
        for frame in (elsewhere, timed, covered, self.world, self.faded_prompt(AndroidTeam()),
                      screenshot('world_pad.png'), screenshot('disconnect.png'), screenshot('unconscious.png'), None):
            t.next_frame.side_effect = [blocked] + [frame] * 12
            with self.assertRaises(PickupLayoutUnconfirmed):
                t.run(count=2, team=SECOND_TEAM)
            self.assertIn('Unconfirmed', t.report['Retreat'])
            t.click.assert_not_called()
            t.click_box.assert_not_called()
        self.down.assert_not_called()

    def test_map_and_nexus_must_be_confirmed_without_losing_pickup_error(self):
        t = self.setup_farm(mock_collect=False, mock_retreat=False)
        blocked = self.faded_prompt()
        blocked[166:210, 1125:1205] = 0
        for frames, buttons in (([blocked], []), ([screenshot('combat_map.png'), screenshot('wanji_travel.png')],
                                                 ['map_nexus'])):
            t.click = Mock()
            t.click_box.reset_mock()
            t.next_frame.side_effect = [blocked, blocked, *frames]
            with self.assertRaises(PickupLayoutUnconfirmed) as caught:
                t.run(team=SECOND_TEAM)
            self.assertEqual(t.report['End reason'], str(caught.exception))
            self.assertIn('not confirmed', t.report['Retreat'])
            t.click.assert_called_once()
            self.assertEqual([c.args[0].name for c in t.click_box.call_args_list], buttons)

    def test_receipt_errors_never_allow_map_or_reentry(self):
        t = self.setup_farm(mock_collect=False, mock_retreat=False)
        t.click = Mock()
        prompt = self.faded_prompt()
        for error in (CombatStop('Low HP', 'Red health bar'), CombatInputUnconfirmed('input'),
                      PickupLayoutUnconfirmed('layout')):
            with self.subTest(error=error):
                t.confirm_absorption = Mock(side_effect=error)
                t.click_box.reset_mock()
                t.travel.reset_mock()
                t.next_frame.side_effect = [prompt, prompt.copy(), prompt]
                if isinstance(error, CombatStop):
                    t.run(count=2, team=SECOND_TEAM)
                else:
                    with self.assertRaises(type(error)):
                        t.run(count=2, team=SECOND_TEAM)
                self.assertEqual(t.report['End reason'], str(error))
                self.assertEqual(t.report['Echoes absorbed'], 0)
                self.assertNotIn('Retreat', t.report)
                t.travel.assert_called_once()
                t.click_box.assert_called_once()
                self.assertEqual(t.click_box.call_args.args[0].name, 'absorb')
                t.click.assert_not_called()

    def test_last_trip_cannot_inherit_previous_retreat_or_retry_a_tap(self):
        t = self.setup_farm(mock_collect=False, mock_retreat=False)
        t.click = Mock()
        prompt = self.faded_prompt()
        home = screenshot('combat_verina_upper.png')
        t.next_frame.side_effect = [prompt, prompt.copy(), home, screenshot('combat_map.png'),
                                    screenshot('nexus.png'), home, prompt, prompt.copy()]
        t.confirm_absorption = Mock(side_effect=[True, CombatStop('Unknown', 'Absorption unconfirmed')])
        report = t.run(count=3, team=SECOND_TEAM)
        self.assertEqual(report['Boss defeats'], 2)
        self.assertEqual(report['Echoes absorbed'], 1)
        self.assertNotIn('Retreat', report)
        self.assertEqual(report['End reason'], 'Absorption unconfirmed')
        self.assertEqual(t.fight.call_count, 2)
        self.assertEqual([c.args[0].name for c in t.click_box.call_args_list],
                         ['absorb', 'map_nexus', 'fast_travel', 'absorb'])
        t.click.assert_called_once()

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
