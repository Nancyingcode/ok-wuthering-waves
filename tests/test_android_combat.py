import unittest
from itertools import count
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import cv2
from ok.feature.FeatureSet import FeatureSet

from src.mumu import daily_config
from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidAutoCombatTask import (ATTACK, ECHO, LIBERATION, AndroidAutoCombatTask, CombatStop, boss_visible,
                                           enemy_visible, hiyuki_heavy_ready, hiyuki_second_stage, liberation_ready,
                                           lucilla_transformed, touch_pulse)
from src.task.AndroidCombatTask import SKILL, AndroidCombatTask, portraits, return_slot, skill_cooldown
from tests.test_android_daily import ROOT, screenshot


class AndroidCombatCase(unittest.TestCase):
    task_class = AndroidCombatTask

    @classmethod
    def setUpClass(cls):
        cls.features = FeatureSet(False, None, 0.002, 0.002, **daily_config()['template_matching'])

    def setUp(self):
        self.down = Mock(return_value=0)
        self.up = Mock(return_value=0)
        lib = SimpleNamespace(nemu_input_event_finger_touch_down=self.down, nemu_input_event_finger_touch_up=self.up)
        self.ipc = SimpleNamespace(lib=lib, connect_id=42, display_id=0, instance_id=3)
        self.capture = SimpleNamespace(nemu_impl=SimpleNamespace(nemu_ipc=self.ipc), get_frame=Mock())
        self.manager = SimpleNamespace(capture_method=self.capture, index=3, verify_target=Mock())
        self.executor = SimpleNamespace(device_manager=self.manager, current_task=None, exit_event=Event(),
                                        check_enabled=Mock(), blocked_by_pause=Mock(return_value=False),
                                        config={'client': 'cloud'}, feature_set=self.features, scene=None, debug=False)
        self.task = self.task_class(self.executor, None)
        self.task.next_frame = Mock()
        self.task.sleep = Mock()
        self.world = screenshot('combat_touch.png')


class TestAndroidCombat(AndroidCombatCase):
    def test_nested_release_on_stop(self):
        touch = MuMuTouch(self.executor)
        with self.assertRaisesRegex(RuntimeError, 'interrupted'):
            with touch.finger(1, 202, 544) as drag:
                drag(202, 474)
                with touch.finger(2, 1133, 508):
                    self.executor.exit_event.set()
                    touch.hold(1)
        self.assertEqual(self.down.call_args_list, [call(42, 0, 1, 202, 544), call(42, 0, 1, 202, 474),
                                                   call(42, 0, 2, 1133, 508)])
        self.assertEqual(self.up.call_args_list, [call(42, 0, 2), call(42, 0, 1)])
        self.assertFalse(touch.active)

    def test_pause_and_failed_second_finger_release_first(self):
        touch = MuMuTouch(self.executor)
        with self.assertRaisesRegex(RuntimeError, 'interrupted'):
            with touch.finger(1, 202, 544):
                self.executor.current_task = SimpleNamespace(paused=True)
                touch.hold(1)
        self.up.assert_called_once_with(42, 0, 1)
        self.executor.current_task = None
        self.up.reset_mock()
        self.down.side_effect = [0, 1]
        with self.assertRaisesRegex(RuntimeError, 'down failed'):
            with touch.finger(1, 202, 544), touch.finger(2, 1133, 508):
                self.fail('Second finger should have failed')
        self.assertEqual(self.up.call_args_list, [call(42, 0, 2), call(42, 0, 1)])

    def test_missing_ipc_or_wrong_instance_never_touches(self):
        self.task.next_frame.return_value = self.world
        self.manager.index = 1
        with self.assertRaisesRegex(RuntimeError, 'IPC'):
            self.task.run()
        self.manager.capture_method = SimpleNamespace()
        with self.assertRaisesRegex(RuntimeError, 'IPC'):
            self.task.run()
        self.down.assert_not_called()
        self.up.assert_not_called()

    def test_invalid_contact_or_changed_connection(self):
        touch = MuMuTouch(self.executor)
        with self.assertRaises(ValueError), touch.finger(1, 1280, 540):
            self.fail('Out of bounds')
        self.down.assert_not_called()
        self.up.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, 'connection changed'):
            with touch.finger(1, 202, 544) as drag:
                self.ipc.connect_id = 43
                drag(202, 474)
        self.down.assert_called_once()
        self.up.assert_not_called()

    def test_blocked_layout_and_cooldown_prevent_input(self):
        missing = self.world.copy()
        missing[245:320, 1130:1220] = 0
        for frame in [missing, self.world // 2, screenshot('world_pad.png'), screenshot('combat_cooldown.png')]:
            self.task.next_frame.return_value = frame
            self.task.report = {'stale': True}
            with self.assertRaises(RuntimeError):
                self.task.run()
            self.assertIsNone(self.task.report)
        self.down.assert_not_called()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_complete_sequence_on_ipc_frames(self, hold):
        switched = screenshot('combat_switched.png')
        cooling = screenshot('combat_cooldown.png')
        skill = screenshot('combat_skill.png')
        self.assertTrue(skill_cooldown(skill))
        self.assertTrue(skill_cooldown(cooling))
        self.task.next_frame.side_effect = [self.world, self.world, cooling, switched, self.world]
        moving = screenshot('combat_moving.png')
        self.capture.get_frame.side_effect = [self.world, moving, moving, screenshot('combat_jump.png'),
                                              None, self.world, skill]
        self.executor.frame = cooling
        self.executor.wait_condition = lambda check, *args, **kwargs: check()
        report = self.task.run()
        self.assertEqual(list(report.values()), ['Yes'] * 4)
        self.assertEqual([args.args[2] for args in self.up.call_args_list], [2, 1, 1, 1, 1])
        self.assertEqual(self.down.call_count, 10)
        self.manager.verify_target.assert_called_with('com.kuro.cloudgame')

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_no_simultaneous_feedback_stops_before_skill(self, hold):
        moving = screenshot('combat_moving.png')
        self.task.next_frame.return_value = self.world
        self.capture.get_frame.return_value = moving
        with self.assertRaisesRegex(RuntimeError, 'Simultaneous'):
            self.task.run()
        self.assertEqual(self.up.call_args_list, [call(42, 0, 2), call(42, 0, 1)])

    def test_reordered_team_and_ambiguous_switch(self):
        before = portraits(self.world)
        after = portraits(screenshot('combat_switched.png'))
        self.assertEqual(return_slot(before, after), 0)
        self.assertEqual(return_slot(before, after[::-1]), 1)
        self.assertIsNone(return_slot(before, before))
        self.assertIsNone(return_slot(before, [after[0], after[0]]))
        self.assertIsNone(return_slot(before, [before[1], before[1]]))


class TestAndroidAutoCombat(AndroidCombatCase):
    task_class = AndroidAutoCombatTask

    def setUp(self):
        super().setUp()
        self.task.config = {}
        self.lucilla = screenshot('combat_switched.png')
        # Simulate the outgoing character replacing the lower reserve.
        self.suisui = self.world.copy()
        self.suisui[248:310, 1140:1210] = self.lucilla[156:218, 1140:1210]
        self.feedback = self.world.copy()
        self.feedback[400:690, 765:1250] = screenshot('combat_buttons.png')
        self.capture.get_frame.return_value = self.feedback
        clock = patch('src.task.AndroidAutoCombatTask.monotonic', side_effect=count(step=0.1))
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    @staticmethod
    def with_enemy(frame, name='cloud_game_combat'):
        source = cv2.imread(str(ROOT / 'tests/images' / (name + '.png')))
        height = round(1280 * source.shape[0] / source.shape[1])
        scene = cv2.resize(source, (1280, height), interpolation=cv2.INTER_AREA)
        # Replay the existing combat footage region with the Android HUD.
        result = frame.copy()
        bottom = min(475, height)
        result[32:bottom, 390:895] = scene[32:bottom, 390:895]
        return result

    def test_partial_track_at_scene_boundary_is_not_an_enemy(self):
        frame = self.world.copy()
        frame[435:477] = screenshot('combat_clipped_track.png')
        self.assertFalse(enemy_visible(frame, in_combat=True))

    def test_enemy_regions_and_idle_screens(self):
        for name in ('cloud_game_combat', 'in_combat', 'fleurdelys_health_bar'):
            self.assertTrue(enemy_visible(self.with_enemy(self.world, name)), name)
        for frame in (self.world, self.lucilla, self.feedback, self.with_enemy(self.world, 'in_combat3')):
            self.assertFalse(enemy_visible(frame))

    def replay(self, name, x, y, base=None):
        # Keep only anonymous HUD regions from the live 1280x720 captures.
        frame = (self.world if base is None else base).copy()
        crop = screenshot(f'combat_{name}.png')
        h, w = crop.shape[:2]
        frame[y:y + h, x:x + w] = crop
        return frame

    def test_android_bars_and_red_scenery(self):
        boss = self.replay('boss', 442, 35)
        self.assertTrue(boss_visible(boss))
        self.assertTrue(enemy_visible(boss))
        staggered = self.replay('staggered', 442, 35)
        self.assertTrue(boss_visible(staggered))
        staggered[39:45, 455:830] = 0
        self.assertFalse(boss_visible(staggered))
        boss[35:49, 442:846] = 0
        self.assertFalse(enemy_visible(boss))
        for frame in (self.replay('hit', 798, 81), self.replay('striped', 345, 118)):
            self.assertTrue(enemy_visible(frame))
            self.assertFalse(boss_visible(frame))
        foliage = self.replay('foliage', 689, 0)
        self.assertFalse(enemy_visible(foliage))
        self.task.next_frame.return_value = foliage
        self.assertEqual(self.task.run()['Confirmed switches'], 0)
        self.down.assert_not_called()

    def test_nearly_empty_boss_bar_requires_fill_and_both_edges(self):
        for name in ('boss_sliver', 'boss_sliver_staggered'):
            with self.subTest(name=name):
                frame = self.replay(name, 442, 35)
                self.assertTrue(boss_visible(frame))
                self.assertTrue(enemy_visible(frame))
                empty = frame.copy()
                empty[38:44, 452:479] = 0
                self.assertFalse(boss_visible(empty))
                for y in (37, 44):
                    missing_edge = frame.copy()
                    missing_edge[y, 480:830] = 0
                    self.assertFalse(boss_visible(missing_edge))

    def test_short_normal_bar_needs_level_and_gauge_after_engagement(self):
        frame = self.replay('hit', 798, 81)
        frame[107:119, 845:1061] = 25
        self.assertFalse(enemy_visible(frame))
        self.assertTrue(enemy_visible(frame, in_combat=True))
        for region in (slice(81, 106), slice(119, 129)):
            incomplete = frame.copy()
            incomplete[region, 798:1061] = 0
            self.assertFalse(enemy_visible(incomplete, in_combat=True))
        self.assertFalse(enemy_visible(self.replay('foliage', 689, 0), in_combat=True))

    def test_small_enemy_sliver_requires_level_and_both_track_edges(self):
        for name in ('small_bar1', 'small_bar2'):
            frame = self.replay(name, 800, 180)
            self.assertFalse(enemy_visible(frame))
            self.assertTrue(enemy_visible(frame, in_combat=True))
            for rows in (slice(180, 200), slice(200, 203), slice(207, 211)):
                occluded = frame.copy()
                occluded[rows, 800:906] = 0
                self.assertFalse(enemy_visible(occluded, in_combat=True))

    def test_controller_navigation_requires_safe_world_and_settings(self):
        pad = screenshot('world_pad.png')
        self.task.wait_page = Mock(side_effect=['terminal', 'world'])
        self.task.click_box = Mock()
        settings = screenshot('pad_settings.png')
        self.task.next_frame.side_effect = [pad, pad, screenshot('terminal_pad.png'), settings, self.world]
        self.assertIs(self.task.prepare_touch(), self.world)
        targets = [c.args[0].name for c in self.task.click_box.call_args_list]
        self.assertEqual(targets, ['world_pad_menu', 'pad_settings_gear', 'exit_controller'])
        self.task.click_box.reset_mock()
        for blocked in (self.replay('boss', 442, 35, pad), pad // 2, self.world):
            self.task.next_frame.side_effect = [pad, blocked]
            with self.assertRaises(RuntimeError):
                self.task.prepare_touch()
        self.task.click_box.assert_not_called()

    def test_combat_stop_evidence_without_input(self):
        self.task.screenshot = Mock()
        self.task.click = Mock()
        for frame, outcome in ((screenshot('disconnected.png'), 'Disconnected'),
                               (screenshot('cloud_error.png'), 'Disconnected'),
                               (screenshot('unconscious.png'), 'Death'),
                               (self.replay('active_low', 524, 672), 'Low HP'),
                               (self.replay('low_hp', 1110, 145), 'Low HP')):
            self.task.next_frame.return_value = frame
            report = self.task.run()
            self.assertEqual(report['Combat result'], outcome)
            self.assertEqual(report['Combat time (s)'], 0)
            self.assertIs(self.task.screenshot.call_args.kwargs['frame'], frame)
        self.task.click.assert_not_called()
        self.down.assert_not_called()

    def test_recovery_only_travels_to_confirmed_nexus_once(self):
        self.task.config['Recover at beacon'] = True
        self.task.click = Mock()
        self.task.click_box = Mock()
        low = self.replay('low_hp', 1110, 145)
        healed = self.world.copy()
        healed[677:684, 537:735] = 255
        self.task.next_frame.side_effect = [low] * 3 + [screenshot('combat_map.png'), screenshot('nexus.png'),
                                                        self.world, healed]
        report = self.task.run()
        self.assertEqual(report['Combat result'], 'Low HP')
        self.assertEqual(report['Beacon recovery'], 'Confirmed')
        self.assertEqual([c.args[0].name for c in self.task.click_box.call_args_list], ['map_nexus', 'fast_travel'])
        self.down.assert_not_called()

        wrong = screenshot('nexus.png')
        wrong[:100] = 0
        self.task.click_box.reset_mock()
        self.task.next_frame.side_effect = [low] * 3 + [screenshot('combat_map.png'), wrong]
        with self.assertRaisesRegex(RuntimeError, 'Nexus'):
            self.task.run()
        self.assertEqual(self.task.report['Beacon recovery'], 'Unconfirmed')
        self.task.click_box.assert_called_once()

    def test_zero_hp_precedes_red_bar_animation_and_forced_switch(self):
        for i in range(1, 4):
            zero = self.replay(f'zero{i}', 524, 672)
            self.task.next_frame.side_effect = [zero, zero]
            self.assertEqual(self.task.run()['Combat result'], 'Death')
            nonzero = zero.copy()
            nonzero[676:685, 605:607] = 255
            self.assertEqual(self.task.health_warning(nonzero)[0], 'Low HP')
        self.down.assert_not_called()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_victory_requires_new_repeated_evidence_after_engagement(self, hold):
        evidence = screenshot('combat_result.png')
        for region, reason in ((slice(270, 350), 'Echo appeared'), (slice(380, 470), 'Boss reward appeared')):
            start = self.replay('boss', 442, 35) if reason == 'Boss reward appeared' else self.replay('hit', 798, 81)
            end = self.suisui.copy()
            end[region, :1000] = evidence[region, :1000]
            stale = start.copy()
            stale[region, :1000] = evidence[region, :1000]
            for initial, samples, expected in ((start, [end, end], 'Victory'), (stale, [end, end], 'Disengaged'),
                                               (start, [end], 'Disengaged')):
                self.down.reset_mock()
                self.clock.side_effect = count(step=0.1)
                self.task.next_frame.side_effect = [initial] * 3 + [self.suisui] + samples + [self.suisui] * 40
                report = self.task.run()
                self.assertEqual(report['Combat result'], expected)
                self.assertGreater(report['Combat time (s)'], 0)
                if expected == 'Victory':
                    self.assertEqual(report['End reason'], reason)
                self.down.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_kill_during_switch_observes_result_without_repress(self, hold):
        start = self.replay('boss', 442, 35)
        end = self.replay('covered_reward', 816, 260)
        self.task.next_frame.side_effect = [start] * 3 + [self.world] * 6 + [end, end]
        result = self.task.run()
        self.assertEqual(result['Combat result'], 'Victory')
        self.assertEqual(result['Confirmed switches'], 0)
        self.down.assert_called_once_with(42, 0, 1, 1173, 278)
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_disconnect_while_switching_never_retries(self, hold):
        start = self.replay('boss', 442, 35)
        self.task.next_frame.side_effect = [start] * 3 + [screenshot('disconnected.png')]
        self.assertEqual(self.task.run()['Combat result'], 'Disconnected')
        self.down.assert_called_once()
        self.up.assert_called_once()

    def test_victory_banner_requires_exact_title_and_prior_combat(self):
        self.task.ocr = Mock(return_value=[SimpleNamespace(name='挑战成功')])
        blocked = self.world // 2
        self.assertFalse(self.task.victory_banner(blocked))
        self.task.engaged_at = 1
        self.assertTrue(self.task.victory_banner(blocked))
        self.assertFalse(self.task.victory_banner(self.replay('boss', 442, 35)))
        self.task.ocr.return_value = [SimpleNamespace(name='击败万匣牢·朽躯')]
        self.assertFalse(self.task.victory_banner(blocked))

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_slow_motion_during_switch_waits_for_two_result_titles(self, hold):
        start = self.replay('boss', 442, 35)
        blocked = self.world // 2
        title = [SimpleNamespace(name='挑战成功')]
        self.task.ocr = Mock(side_effect=[[], title, [], title, title])
        self.task.next_frame.side_effect = [start] * 3 + [blocked] * 7 + [self.world] + [blocked] * 3
        result = self.task.run()
        self.assertEqual(result['End reason'], 'Victory banner')
        self.assertEqual(self.task.ocr.call_count, 5)
        self.down.assert_called_once()
        self.up.assert_called_once()

    def test_old_echo_does_not_prove_boss_victory(self):
        self.task.boss_fight = True
        old_echo = screenshot('combat_result.png')
        old_echo[380:470] = 0
        self.assertFalse(self.task.drops(old_echo))

    def test_absorb_panel_still_requires_a_chest_behind_it(self):
        self.task.boss_fight = True
        end = self.replay('covered_reward', 816, 260)
        original = end.copy()
        self.assertEqual(self.task.drops(end), {'Boss reward appeared'})
        self.assertTrue((end == original).all())
        end[275:307, 945:976] = 50
        self.assertFalse(self.task.drops(end))

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_offscreen_reward_requires_low_boss_objective_and_new_stable_echo(self, hold):
        start = self.replay('boss', 442, 35)
        low = self.replay('boss_sliver', 442, 35, self.suisui)
        objective = self.replay('objective', 30, 299, low)
        previous = self.replay('echo1', 444, 251, objective)
        end = [self.replay(f'echo{i}', 444, 251, self.suisui) for i in range(1, 4)]
        for before, frames, expected in ((objective, end, 'Victory'), (low, end, 'Disengaged'),
                                         (previous, end, 'Disengaged'), (objective, end[:2], 'Disengaged')):
            self.clock.side_effect = count(step=0.1)
            self.task.next_frame.side_effect = [start] * 3 + [self.suisui, before] + frames + [self.suisui] * 35
            self.assertEqual(self.task.run()['Combat result'], expected)

    def late_boss_frames(self):
        low = self.replay('boss_late', 442, 35, self.suisui)
        objective = self.replay('objective', 30, 299, low)
        # On the bright floor the old white-pixel count still sees "text".
        floor = self.replay('objective_floor', 30, 299, self.suisui)
        end = [self.replay(f'echo{i}', 444, 251, floor) for i in range(1, 4)]
        return objective, end

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_boss_enters_final_phase_during_liberation_before_flash(self, hold):
        low, end = self.late_boss_frames()
        ready = self.replay('liberation', 780, 525, low)
        flash = low.copy()
        flash[:350] = 255
        self.task.engaged_at = 1
        self.task.boss_fight = True
        self.task.next_frame.side_effect = [ready, flash, self.suisui, self.suisui] + end
        self.task.cast_liberation(MuMuTouch(self.executor), 'suisui', 90)
        with self.assertRaisesRegex(CombatStop, 'Echo appeared') as stop:
            self.task.action_frame('suisui', 90, False)
        self.assertEqual(stop.exception.outcome, 'Victory')
        self.assertEqual(self.task.info['Confirmed liberations'], 1)
        self.down.assert_called_once()
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_tracker_obscured_chest_requires_new_marker_and_three_new_echo_frames(self, hold):
        start = self.replay('boss', 442, 35)
        tracked = self.replay('objective', 30, 299, self.replay('boss', 442, 35, self.suisui))
        cast = self.replay('liberation', 780, 525, tracked)
        _, echo = self.late_boss_frames()

        def with_marker(frame):
            return self.replay('tracker_reward', 220, 230, frame)

        end = [with_marker(frame) for frame in echo]
        self.task.boss_fight = True
        self.assertTrue(self.task.tracker_reward(end[0]))
        self.assertFalse(self.task.drops(end[0]))
        cases = ((start, cast, end, 'Victory'),
                 (start, cast, echo, 'Disengaged'),
                 (start, cast, [with_marker(self.suisui)] * 3, 'Disengaged'),
                 (start, cast, [end[0], echo[1], end[2]], 'Disengaged'),
                 (with_marker(start), cast, end, 'Disengaged'),
                 (start, with_marker(cast), end, 'Disengaged'),
                 (start, self.replay('echo1', 444, 251, cast), end, 'Disengaged'),
                 (start, cast, [self.replay('objective', 30, 299, f) for f in end], 'Disengaged'))
        for initial, before, samples, expected in cases:
            self.clock.side_effect = count(step=0.25)
            sequence = [initial] * 3 + [before] * 4 + [self.suisui] * 2 + samples
            self.task.next_frame.side_effect = sequence + [self.suisui] * 20
            result = self.task.run()
            self.assertEqual(result['Confirmed liberations'], 1)
            self.assertEqual(result['Combat result'], expected)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_switch_observes_low_boss_but_excludes_old_echo_and_tracker(self, hold):
        start = self.replay('boss', 442, 35)
        old = self.replay('echo1', 444, 251, start)
        low, end = self.late_boss_frames()
        tracked = [self.replay('objective', 30, 299, frame) for frame in end]
        for initial, frames, expected in ((start, end, 'Victory'), (old, end, 'Disengaged'),
                                          (start, tracked, 'Disengaged'), (start, end[:2], 'Disengaged')):
            self.down.reset_mock()
            self.clock.side_effect = count(step=0.1)
            self.task.next_frame.side_effect = [initial] * 3 + [low] + frames + [self.suisui] * 40
            self.assertEqual(self.task.run()['Combat result'], expected)
            self.down.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_unconfirmed_skill_observes_kill_without_counting_or_repeating(self, hold):
        low, end = self.late_boss_frames()
        self.task.engaged_at = 1
        self.task.boss_fight = True
        self.capture.get_frame.return_value = low
        self.task.next_frame.side_effect = [self.suisui] * 15 + end
        with self.assertRaisesRegex(CombatStop, 'Echo appeared') as stop:
            self.task.use_button(MuMuTouch(self.executor), SKILL, 'suisui', before=low, deadline=90)
        self.assertEqual(stop.exception.outcome, 'Victory')
        self.assertEqual(self.task.info.get('Confirmed combat inputs', 0), 0)
        self.down.assert_called_once()
        self.up.assert_called_once()

    def test_distant_enemy_needs_level_track_and_partial_gauge(self):
        frame = self.replay('distant_track', 718, 233)
        self.assertFalse(enemy_visible(frame))
        self.assertTrue(enemy_visible(frame, in_combat=True))
        for top, bottom in ((233, 249), (250, 257), (257, 265)):
            hidden = frame.copy()
            hidden[top:bottom, 758:851] = 0
            if top == 257:
                hidden[top:bottom, 718:758] = 0
            self.assertFalse(enemy_visible(hidden, in_combat=True), top)

    def test_close_enemy_label_can_start_beyond_the_red_fill(self):
        frame = self.replay('offset_label', 525, 158)
        self.assertFalse(enemy_visible(frame))
        self.assertTrue(enemy_visible(frame, in_combat=True))
        for top, bottom in ((158, 190), (198, 211)):
            hidden = frame.copy()
            hidden[top:bottom, 525:780] = 0
            self.assertFalse(enemy_visible(hidden, in_combat=True))

    def test_near_striped_hp_needs_label_borders_and_separate_gauge(self):
        frame = self.replay('near_stripes', 830, 71)
        self.assertFalse(enemy_visible(frame))
        self.assertTrue(enemy_visible(frame, in_combat=True))
        for top, bottom in ((71, 96), (98, 102), (107, 111), (112, 121)):
            hidden = frame.copy()
            hidden[top:bottom, 830:1100] = 0
            self.assertFalse(enemy_visible(hidden, in_combat=True), top)

    def test_reflections_require_three_bright_controls_in_combat(self):
        frame = self.replay('glare_run', 1097, 470)
        frame = self.replay('glare_terminal', 1176, 30, frame)
        self.assertFalse(self.task.ready(frame))
        self.task.engaged_at = 1
        self.assertTrue(self.task.ready(frame))
        self.assertFalse(self.task.ready(frame // 2))
        for x, y in ((1105, 475), (1101, 602), (1181, 35)):
            blocked = frame.copy()
            blocked[y:y + 65, x:x + 65] = 0
            self.assertFalse(self.task.ready(blocked))

    def test_occlusion_requires_two_new_sightings_and_same_character(self):
        self.task.engaged_at = 1
        enemy = self.replay('boss', 442, 35)
        blocked = self.world // 2
        self.task.next_frame.side_effect = [blocked] * 10 + [enemy, blocked, enemy, enemy]
        frame, _ = self.task.action_frame('hiyuki', 90, False)
        self.assertIs(frame, enemy)
        self.assertEqual(self.task.next_frame.call_count, 14)
        self.task.next_frame.side_effect = [blocked, self.replay('boss', 442, 35, self.suisui)]
        with self.assertRaisesRegex(RuntimeError, 'active character'):
            self.task.action_frame('hiyuki', 90, False)
        self.down.assert_not_called()

    def test_occlusion_does_not_prove_death_or_victory(self):
        self.task.next_frame.return_value = self.world // 2
        self.task.screenshot = Mock()
        with self.assertRaisesRegex(RuntimeError, 'layout'):
            self.task.run()
        self.assertEqual(self.task.report['Combat result'], 'Unknown')
        self.task.screenshot.assert_called_once()
        self.down.assert_not_called()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_low_health_during_switch_prevents_retry(self, hold):
        start = self.replay('boss', 442, 35)
        low = self.replay('low_hp', 1110, 145, start)
        self.task.next_frame.side_effect = [start] * 3 + [low, low]
        self.assertEqual(self.task.run()['Combat result'], 'Low HP')
        self.down.assert_called_once()
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_unconfirmed_combo_ends_without_counting_or_replaying(self, hold):
        enemy = self.replay('boss', 442, 35)
        self.capture.get_frame.return_value = enemy
        self.task.next_frame.return_value = enemy
        self.task.info_set('Confirmed combat inputs', 1)
        result = self.task.use_button(MuMuTouch(self.executor), ATTACK, 'hiyuki', before=enemy,
                                      deadline=90, in_combo=True)
        self.assertIs(result, False)
        self.assertEqual(self.task.info['Confirmed combat inputs'], 1)
        self.down.assert_called_once()
        self.up.assert_called_once()

    def test_boss_sliver_keeps_combat_until_the_bar_disappears(self):
        low = self.replay('boss_sliver', 442, 35)
        self.task.next_frame.side_effect = [self.world, low, low] + [self.world] * 50
        state = self.task.action_frame('hiyuki', 90, False)
        self.assertIsNotNone(state)
        self.assertEqual(self.task.next_frame.call_count, 3)
        self.assertIsNone(self.task.action_frame('hiyuki', 90, False))

    def test_depleted_gauge_only_sustains_combat_with_boss_status(self):
        depleted = self.replay('boss_depleted', 385, 21)
        self.task.next_frame.return_value = depleted
        self.assertIsNone(self.task.action_frame('hiyuki', 90, False, entering=True))
        self.assertIsNotNone(self.task.action_frame('hiyuki', 90, False))
        for region in ((slice(21, 62), slice(385, 430)), (slice(35, 49), slice(442, 846))):
            incomplete = depleted.copy()
            incomplete[region] = 0
            self.task.next_frame.return_value = incomplete
            self.assertIsNone(self.task.action_frame('hiyuki', 90, False))

    def test_shifted_intro_portraits_and_defeated_reserve(self):
        self.assertEqual(self.task.team(self.replay('intro', 1110, 145)),
                         ('lucilla', {'suisui': 0, 'hiyuki': 1}))
        self.assertEqual(self.task.team(self.replay('low_hp', 1110, 145)),
                         ('suisui', {'lucilla': 0, 'hiyuki': 1}))
        down = self.replay('defeated', 1110, 145)
        self.assertIsNone(self.task.team(down))
        self.task.next_frame.return_value = down
        self.assertEqual(self.task.run()['Combat result'], 'Death')
        self.down.assert_not_called()

    def test_combat_button_states(self):
        self.assertTrue(skill_cooldown(self.replay('timer', 874, 599)))
        self.assertTrue(touch_pulse(self.replay('pulse', 935, 476), ATTACK))
        self.assertFalse(touch_pulse(self.world, ATTACK))
        self.assertTrue(liberation_ready(self.replay('liberation', 780, 525)))
        self.assertFalse(liberation_ready(self.world))
        flash = self.world.copy()
        flash[525:622, 780:878] = 255
        self.assertFalse(liberation_ready(flash))

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_first_cast_unlocks_a_lit_finisher(self, hold):
        finisher = self.replay('finisher', 780, 525)
        self.assertTrue(liberation_ready(finisher))
        self.assertTrue(hiyuki_second_stage(finisher))
        blue = self.replay('blue_finisher', 780, 525)
        self.assertTrue(liberation_ready(blue))
        self.assertTrue(hiyuki_second_stage(blue))
        self.assertFalse(hiyuki_second_stage(self.replay('liberation', 780, 525)))
        self.assertTrue(hiyuki_heavy_ready(self.replay('heavy', 941, 489)))
        self.assertFalse(hiyuki_heavy_ready(self.world))
        self.task.next_frame.side_effect = [None, blue, blue, None, self.world, self.world]
        touch = MuMuTouch(self.executor)
        self.task.cast_liberation(touch, 'hiyuki', 90)
        self.task.cast_liberation(touch, 'hiyuki', 90, finisher=True)
        self.assertEqual(hold.call_args_list, [call(0.12), call(0.75)])
        self.assertEqual(self.task.info['Confirmed liberations'], 2)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_liberation_waits_for_hud_and_energy_change(self, hold):
        ready = self.replay('liberation', 780, 525, self.suisui)
        self.task.next_frame.side_effect = [ready, None, self.suisui, None, self.suisui, self.suisui]
        self.task.cast_liberation(MuMuTouch(self.executor), 'suisui', 90)
        self.assertEqual(self.task.next_frame.call_count, 6)
        self.assertEqual(self.task.info['Confirmed liberations'], 1)
        self.down.assert_called_once_with(42, 0, 1, *LIBERATION)
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_liberation_never_retries_or_accepts_another_character(self, hold):
        self.task.next_frame.return_value = self.replay('liberation', 780, 525, self.suisui)
        with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
            self.task.cast_liberation(MuMuTouch(self.executor), 'suisui', 90)
        self.down.assert_called_once()
        self.task.next_frame.return_value = self.world
        with self.assertRaisesRegex(RuntimeError, 'Unexpected active'):
            self.task.cast_liberation(MuMuTouch(self.executor), 'suisui', 90)
        self.assertEqual(self.down.call_count, self.up.call_count)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_waits_for_charge_prompt_to_clear_without_repeating(self, hold):
        enemy = self.replay('boss', 442, 35)
        prompt = self.replay('heavy', 941, 489, enemy)
        for frames, expected in (([prompt, prompt, enemy], None), ([prompt] * 20, False)):
            self.down.reset_mock()
            self.up.reset_mock()
            self.task.next_frame.side_effect = frames
            result = self.task.use_button(MuMuTouch(self.executor), ATTACK, 'hiyuki', heavy=True, deadline=90)
            self.assertIs(result, expected)
            self.down.assert_called_once_with(42, 0, 1, *ATTACK)
            self.up.assert_called_once()
            self.assertGreaterEqual(self.task.next_frame.call_count, 3)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_confirmed_heavy_waits_for_delayed_prompt_clear_within_deadline(self, hold):
        enemy = self.replay('boss', 442, 35)
        prompt = self.replay('heavy_obscured', 935, 476, enemy)
        # Advance time on actual waits, including the charge itself. Reading
        # the clock to check the input budget consumes no simulated time.
        self.clock.side_effect = None
        def advance(seconds):
            self.clock.return_value = round(self.clock.return_value + seconds, 3)

        hold.side_effect = advance
        self.task.sleep.side_effect = advance
        for deadline, count_expected, result_expected in ((90, 31, None), (1, 6, False), (90, 38, False)):
            self.down.reset_mock()
            self.up.reset_mock()
            self.task.next_frame.reset_mock()
            self.clock.return_value = 0
            self.task.next_frame.side_effect = [prompt] * 30 + [enemy] if result_expected is None else [prompt] * 40
            result = self.task.use_button(MuMuTouch(self.executor), ATTACK, 'hiyuki', heavy=True,
                                          before=prompt, deadline=deadline)
            self.assertIs(result, result_expected)
            self.assertEqual(self.task.next_frame.call_count, count_expected)
            self.down.assert_called_once()
            self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_missing_heavy_contact_ends_combo_only_after_same_team_recovers(self, hold):
        enemy = self.replay('boss', 442, 35)
        prompt = self.replay('heavy_obscured', 935, 476, enemy)
        self.assertTrue(hiyuki_heavy_ready(prompt))
        self.capture.get_frame.return_value = prompt
        self.task.next_frame.side_effect = [prompt, enemy, enemy, self.suisui]
        touch = MuMuTouch(self.executor)
        result = self.task.use_button(touch, ATTACK, 'hiyuki', before=prompt, heavy=True, deadline=90)
        self.assertIs(result, False)
        self.assertEqual(self.task.info.get('Confirmed combat inputs', 0), 0)
        self.down.assert_called_once()
        self.up.assert_called_once()
        with self.assertRaisesRegex(RuntimeError, 'charge unconfirmed'):
            self.task.use_button(touch, ATTACK, 'hiyuki', before=prompt, heavy=True, deadline=90)
        self.assertEqual(self.down.call_count, self.up.call_count)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_enhanced_attack_requires_a_fresh_contact_after_previous_ripple(self, hold):
        enemy = self.replay('boss', 442, 35)
        prompt = self.replay('heavy_obscured', 935, 476, enemy)
        pulse = self.replay('pulse', 935, 476, enemy)
        self.capture.get_frame.side_effect = [pulse, prompt, pulse]
        self.task.next_frame.return_value = enemy
        self.task.use_button(MuMuTouch(self.executor), ATTACK, 'hiyuki', before=pulse, heavy=True, deadline=90)
        self.assertEqual(self.capture.get_frame.call_count, 3)
        self.assertEqual(self.task.info['Confirmed combat inputs'], 1)
        self.down.assert_called_once()
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_disconnection_during_charge_releases_and_keeps_dialog(self, hold):
        dialog = screenshot('disconnected.png')
        self.capture.get_frame.return_value = dialog
        with self.assertRaises(CombatStop) as stopped:
            self.task.use_button(MuMuTouch(self.executor), ATTACK, 'hiyuki', heavy=True, deadline=90)
        self.assertEqual(stopped.exception.outcome, 'Disconnected')
        self.assertIs(self.task.last_frame, dialog)
        self.down.assert_called_once()
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_lucilla_checks_blade_between_heavy_attacks(self, hold):
        pistol = self.replay('boss', 442, 35, self.lucilla)
        blade = self.replay('transformed', 985, 525, pistol)
        self.assertFalse(lucilla_transformed(pistol))
        self.assertTrue(lucilla_transformed(blade))
        self.task.next_frame.side_effect = [blade, pistol]
        result = self.task.finish_transformation(MuMuTouch(self.executor), (blade, {}), 90, False)
        self.assertIs(result[0], pistol)
        self.assertEqual(self.down.call_args_list, [call(42, 0, 1, *ATTACK)] * 2)
        self.assertEqual(self.up.call_count, 2)
        self.assertIn(call(0.48), hold.call_args_list)

    def test_portraits_follow_slots_and_reject_duplicates(self):
        self.assertEqual(self.task.team(self.world), ('hiyuki', {'lucilla': 0, 'suisui': 1}))
        self.assertEqual(self.task.team(self.suisui), ('suisui', {'lucilla': 0, 'hiyuki': 1}))
        self.assertEqual(self.task.team(self.lucilla), ('lucilla', {'hiyuki': 0, 'suisui': 1}))
        duplicate = self.world.copy()
        duplicate[248:310, 1140:1210] = duplicate[156:218, 1140:1210]
        self.assertIsNone(self.task.team(duplicate))
        self.assertFalse(self.task.ready(duplicate))

    def test_no_input_for_idle_or_single_enemy_frame(self):
        self.task.next_frame.side_effect = [self.world, self.with_enemy(self.world)] + [self.world] * 100
        report = self.task.run()
        self.assertEqual(report['Confirmed switches'], 0)
        self.assertEqual(report['Combat result'], 'No encounter')
        self.down.assert_not_called()

    def test_blocked_or_wrong_team_clears_state(self):
        self.task.config = {'Practice one rotation': True}
        missing = self.world.copy()
        missing[245:315, 1140:1210] = 0
        for frame in (self.world // 2, screenshot('world_pad.png'), missing):
            self.task.next_frame.return_value = frame
            self.task.report = {'stale': True}
            with self.assertRaises(RuntimeError):
                self.task.run()
            self.assertIsNone(self.task.report)
        self.down.assert_not_called()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_unconfirmed_switch_prevents_attacks(self, hold):
        self.task.config = {'Practice one rotation': True}
        self.task.next_frame.return_value = self.world
        with self.assertRaisesRegex(RuntimeError, 'switch unconfirmed'):
            self.task.run()
        self.down.assert_called_once_with(42, 0, 1, 1173, 278)
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_switch_retry_requires_stable_enemy_and_same_team(self, hold):
        enemy = self.replay('boss', 442, 35)
        self.task.next_frame.side_effect = [enemy] * 6 + [self.suisui]
        self.task.change_character(MuMuTouch(self.executor), 1, 'hiyuki', 'suisui', 90, False)
        self.assertEqual(self.down.call_count, 2)
        self.assertEqual(self.task.info['Confirmed switches'], 1)
        self.down.reset_mock()
        self.task.next_frame.side_effect = [enemy] * 5 + [self.world]
        with self.assertRaisesRegex(RuntimeError, 'switch unconfirmed'):
            self.task.change_character(MuMuTouch(self.executor), 1, 'hiyuki', 'suisui', 90, False)
        self.down.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_fresh_hit_resets_retry_window_with_lit_controls(self, hold):
        enemy = self.replay('boss', 442, 35, self.suisui)
        enemy[677:684, 537:705] = 255
        hit = enemy.copy()
        hit[677:684, 688:705] = 0
        self.task.next_frame.side_effect = [enemy] * 4 + [hit] * 3 + [self.lucilla]
        self.task.change_character(MuMuTouch(self.executor), 0, 'suisui', 'lucilla', 90, False)
        self.down.assert_called_once()
        self.assertEqual(self.task.info['Confirmed switches'], 1)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_dim_skill_after_hit_does_not_count_towards_switch_retry(self, hold):
        enemy = self.replay('boss', 442, 35, self.suisui)
        before = self.replay('suisui_before', 533, 600, enemy)
        hit = self.replay('suisui_hit', 533, 600, enemy)
        recovered = hit.copy()
        recovered[600:675, 874:950] = before[600:675, 874:950]
        self.task.engaged_at = 1
        self.task.info_set('Confirmed switches', 1)
        self.task.next_frame.side_effect = [hit, hit, recovered, recovered]
        state = self.task.action_frame('suisui', 90, False, switching=True)
        self.assertIs(state[0], recovered)
        self.assertEqual(self.task.next_frame.call_count, 4)
        self.task.next_frame.reset_mock()
        # The first hit drains HP. The next frame is still stunned, with
        # no further HP loss. A late switch beats the third recovery frame.
        self.task.next_frame.side_effect = [before] * 3 + [hit, hit, recovered, recovered, self.lucilla]
        self.task.change_character(MuMuTouch(self.executor), 0, 'suisui', 'lucilla', 90, False)
        self.assertEqual(self.task.info['Confirmed switches'], 2)
        self.down.assert_called_once()
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_waits_out_hit_before_switch_and_retry(self, hold):
        enemy = self.replay('boss', 442, 35)
        locked = self.replay('switch_locked', 780, 525, enemy)
        recovered = self.replay('switch_recovered', 780, 525, enemy)
        self.task.next_frame.side_effect = [locked, recovered, locked, recovered, recovered]
        state = self.task.action_frame('hiyuki', 90, False, switching=True)
        self.assertIs(state[0], recovered)
        self.assertEqual(self.task.next_frame.call_count, 5)
        self.task.next_frame.reset_mock()
        self.task.next_frame.side_effect = [recovered] * 5 + [locked] * 3 + [recovered] * 3 + [self.suisui]
        taps = []

        def tap(*args):
            taps.append(self.task.next_frame.call_count)
            return 0

        self.down.side_effect = tap
        self.task.change_character(MuMuTouch(self.executor), 1, 'hiyuki', 'suisui', 90, False)
        self.assertEqual(taps, [0, 11])

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_still_locked_never_retries(self, hold):
        self.task.next_frame.return_value = self.replay('switch_locked', 780, 525, self.replay('boss', 442, 35))
        with self.assertRaisesRegex(RuntimeError, 'switch unconfirmed'):
            self.task.change_character(MuMuTouch(self.executor), 1, 'hiyuki', 'suisui', 90, False)
        self.down.assert_called_once()
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_late_switch_while_locked_never_replays(self, hold):
        locked = self.replay('switch_locked', 780, 525, self.replay('boss', 442, 35))
        self.task.next_frame.side_effect = [locked] * 6 + [self.suisui]
        self.task.change_character(MuMuTouch(self.executor), 1, 'hiyuki', 'suisui', 90, False)
        self.down.assert_called_once()
        self.assertEqual(self.task.info['Confirmed switches'], 1)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_suisui_delayed_skill_timer_confirms_only_one_tap(self, hold):
        before = self.replay('boss', 442, 35, self.suisui)
        cooling = self.replay('suisui_timer', 874, 599, before)
        self.capture.get_frame.return_value = before
        self.task.next_frame.side_effect = [before] * 9 + [cooling]
        self.task.use_button(MuMuTouch(self.executor), SKILL, 'suisui', before=before, deadline=90)
        self.down.assert_called_once_with(42, 0, 1, *SKILL)
        self.up.assert_called_once()
        self.assertEqual(self.task.info['Confirmed combat inputs'], 1)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_suisui_knockback_waits_for_control_without_replaying_skill(self, hold):
        enemy = self.replay('boss', 442, 35, self.suisui)
        before = self.replay('suisui_before', 533, 600, enemy)
        hit = self.replay('suisui_hit', 533, 600, enemy)
        recovered = hit.copy()
        recovered[600:675, 874:950] = before[600:675, 874:950]
        self.capture.get_frame.return_value = hit
        self.task.next_frame.side_effect = [hit] * 14 + [recovered, recovered]
        self.task.use_button(MuMuTouch(self.executor), SKILL, 'suisui', before=before, deadline=90)
        self.down.assert_called_once()
        self.up.assert_called_once()
        self.assertEqual(self.task.info.get('Confirmed combat inputs', 0), 0)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_suisui_small_hit_requires_new_damage_and_both_controls_recovered(self, hold):
        enemy = self.replay('boss', 442, 35, self.suisui)
        before, hit, recovered = [self.replay('double_stun_' + name, 680, 470, enemy)
                                  for name in ('before', 'hit', 'recovered')]
        # A small hit is hidden in the digit noise of the whole-bar estimate.
        # Neither disabled controls alone nor a pre-existing red strip suffices.
        no_damage = hit.copy()
        no_damage[678:683] = before[678:683]
        old_damage = before.copy()
        old_damage[678:683] = hit[678:683]
        echo_lit = hit.copy()
        echo_lit[470:557] = before[470:557]
        partial = recovered.copy()
        partial[470:557] = hit[470:557]
        cases = ((before, no_damage, recovered, False), (old_damage, hit, recovered, False),
                 (before, echo_lit, recovered, False), (before, hit, partial, False),
                 (before, hit, recovered, True))
        for start, disabled, after, interrupted in cases:
            self.down.reset_mock()
            self.up.reset_mock()
            self.task.next_frame.reset_mock()
            self.clock.side_effect = count(step=0.1)
            self.capture.get_frame.return_value = disabled
            self.task.next_frame.side_effect = [disabled] * 8 + [after] * 40
            touch = MuMuTouch(self.executor)
            if interrupted:
                self.task.use_button(touch, SKILL, 'suisui', before=start, deadline=90)
                self.assertEqual(self.task.next_frame.call_count, 10)
            else:
                with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
                    self.task.use_button(touch, SKILL, 'suisui', before=start, deadline=90)
            self.down.assert_called_once()
            self.up.assert_called_once()
            self.assertEqual(self.task.info.get('Confirmed combat inputs', 0), 0)

    def test_second_hit_during_recovery_only_extends_the_original_window_once(self):
        enemy = self.replay('boss', 442, 35, self.suisui)
        before, hit, recovered = [self.replay('double_stun_' + name, 680, 470, enemy)
                                  for name in ('before', 'hit', 'recovered')]
        second = self.replay('second_hit', 535, 676, hit)
        # Reuse the double-stun controls with the second hit's deeper red
        # trail. A repeated dark frame without fresh damage must still expire.
        cases = ((second, 90, 12, 'interrupted'), (hit, 90, 12, 'unconfirmed'),
                 (second, 2, 12, 'unconfirmed'), (second, 90, 20, 'unconfirmed'))
        for next_hit, deadline, duration, expected in cases:
            self.clock.side_effect = count(step=0.25)
            self.task.next_frame.side_effect = [recovered] + [next_hit] * duration + [recovered, recovered]
            result = self.task.wait_for_skill_feedback('suisui', before, hit, deadline, dimmed=hit)
            self.assertEqual(result, expected)
        self.down.assert_not_called()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hit_interrupts_hiyuki_skill_without_replaying_or_counting(self, hold):
        enemy = self.replay('boss', 442, 35)
        before, hit, recovered = [self.replay('hiyuki_' + name, 533, 570, enemy)
                                  for name in ('before', 'hit', 'recovered')]
        self.capture.get_frame.return_value = before
        self.task.next_frame.side_effect = [before] * 7 + [hit, hit, recovered, recovered]
        self.task.use_button(MuMuTouch(self.executor), SKILL, 'hiyuki', before=before, deadline=90)
        self.down.assert_called_once_with(42, 0, 1, *SKILL)
        self.up.assert_called_once()
        self.assertEqual(self.task.info.get('Confirmed combat inputs', 0), 0)
        self.assertEqual(self.task.next_frame.call_count, 11)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_briefly_hidden_skill_waits_for_timer_on_original_character(self, hold):
        before = self.replay('boss', 442, 35, self.suisui)
        self.capture.get_frame.return_value = before
        blocked = before // 2
        cooling = self.replay('suisui_timer', 874, 599, before)
        self.task.next_frame.side_effect = [before] * 7 + [blocked, blocked, cooling]
        self.task.use_button(MuMuTouch(self.executor), SKILL, 'suisui', before=before, deadline=90)
        self.assertEqual(self.task.info['Confirmed combat inputs'], 1)
        self.down.assert_called_once()
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hit_during_ripple_check_then_hidden_enemy_and_partial_heal(self, hold):
        enemy = self.replay('boss', 442, 35)
        before, hit, recovered = [self.replay('stun_' + name, 533, 599, enemy)
                                  for name in ('before', 'hit', 'healed')]
        hidden = self.replay('stun_healed', 533, 599)
        self.capture.get_frame.return_value = before
        self.task.next_frame.side_effect = [hit] * 6 + [hidden, hidden, recovered, hidden, recovered, recovered]
        self.task.use_button(MuMuTouch(self.executor), SKILL, 'hiyuki', before=before, deadline=90)
        self.assertEqual(self.task.next_frame.call_count, 12)
        self.down.assert_called_once()
        self.up.assert_called_once()
        self.assertEqual(self.task.info.get('Confirmed combat inputs', 0), 0)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_skill_and_finisher_must_both_recover_after_lock(self, hold):
        enemy = self.replay('boss', 442, 35)
        before = self.replay('hiyuki_before', 533, 570, enemy)
        hit = self.replay('hiyuki_hit', 533, 570, enemy)
        hit[677:684] = before[677:684]
        locked = self.replay('switch_locked', 780, 525, hit)
        partial = self.replay('switch_locked', 780, 525, before)
        restored = self.replay('switch_recovered', 780, 525, before)
        self.capture.get_frame.return_value = locked
        self.task.next_frame.side_effect = [locked] * 8 + [partial, partial, restored, restored]
        self.task.use_button(MuMuTouch(self.executor), SKILL, 'hiyuki', before=before, deadline=90)
        self.assertEqual(self.task.next_frame.call_count, 12)
        self.down.assert_called_once_with(42, 0, 1, *SKILL)
        self.up.assert_called_once()
        self.assertEqual(self.task.info.get('Confirmed combat inputs', 0), 0)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_unconfirmed_skill_requires_damage_and_recovery(self, hold):
        enemy = self.replay('boss', 442, 35)
        before, hit, recovered = [self.replay('hiyuki_' + name, 533, 570, enemy)
                                  for name in ('before', 'hit', 'recovered')]
        self.capture.get_frame.return_value = before
        wrong_team = self.replay('hiyuki_recovered', 533, 570, self.replay('boss', 442, 35, self.suisui))
        lost_enemy = self.replay('hiyuki_recovered', 533, 570)
        for last, after in ((hit, before), (hit, hit), (before, recovered), (hit, lost_enemy), (hit, wrong_team)):
            self.down.reset_mock()
            self.clock.side_effect = count(step=0.1)
            self.task.next_frame.side_effect = [last] * 8 + [after] * 40
            with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
                self.task.use_button(MuMuTouch(self.executor), SKILL, 'hiyuki', before=before, deadline=90)
            self.down.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_delay_cannot_extend_combat_deadline(self, hold):
        before = self.replay('hiyuki_before', 533, 570, self.replay('boss', 442, 35))
        hit = self.replay('hiyuki_hit', 533, 570, before)
        recovered = self.replay('hiyuki_recovered', 533, 570, before)
        self.capture.get_frame.return_value = before
        self.task.next_frame.side_effect = [hit] * 8 + [recovered, recovered]
        with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
            self.task.use_button(MuMuTouch(self.executor), SKILL, 'hiyuki', before=before, deadline=0.15)
        self.down.assert_called_once()
        self.up.assert_called_once()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_liberation_setting_and_practice(self, hold):
        ready = self.replay('liberation', 780, 525, self.suisui)
        for practice, enabled in ((False, True), (False, False), (True, True)):
            self.task.config = {'Practice one rotation': practice, 'Use Liberation': enabled}
            frames = iter([self.world, ready, self.lucilla, self.world])
            self.task.next_frame.side_effect = None
            self.task.next_frame.return_value = self.replay('boss', 442, 35, next(frames))
            self.down.reset_mock()
            self.clock.side_effect = count(step=0.1)

            def tap(handle, display, finger, x, y):
                if x == 1173:
                    self.task.next_frame.return_value = self.replay('boss', 442, 35, next(frames))
                elif (x, y) == LIBERATION:
                    self.task.next_frame.return_value = self.replay('boss', 442, 35, self.suisui)
                elif x == ATTACK[0] and not practice:
                    self.clock.side_effect = count(start=91)
                return 0

            self.down.side_effect = tap
            report = self.task.run()
            expected = int(enabled and not practice)
            self.assertEqual(report['Confirmed liberations'], expected)
            self.assertEqual(self.down.call_args_list.count(call(42, 0, 1, *LIBERATION)), expected)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_practice_restores_team_and_skips_cooldowns(self, hold):
        self.task.config = {'Practice one rotation': True}
        frames = iter([self.world, self.suisui, self.lucilla, self.feedback])
        self.task.next_frame.return_value = next(frames)

        def tap(handle, display, finger, x, y):
            if x == 1173:
                self.task.next_frame.return_value = next(frames)
            return 0

        self.down.side_effect = tap
        result = self.task.run()
        self.assertEqual(result['Completed rotations'], 1)
        self.assertEqual(result['Confirmed switches'], 3)
        self.assertEqual(result['Confirmed combat inputs'], 14)
        self.assertEqual(self.up.call_count, self.down.call_count)
        self.assertIn(call(1.25), hold.call_args_list)
        self.assertTrue(skill_cooldown(self.feedback, ECHO))
        self.assertTrue(skill_cooldown(self.feedback, SKILL))

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_auto_reacquires_then_stops_on_target_loss(self, hold):
        start = self.with_enemy(self.world)
        engaged = self.with_enemy(self.suisui)
        self.task.next_frame.side_effect = [
            start, start, start, self.suisui, self.suisui, engaged, engaged, *([self.suisui] * 35),
        ]
        result = self.task.run()
        self.assertEqual(result['Combat result'], 'Disengaged')
        self.assertEqual(result['Completed rotations'], 0)
        self.assertEqual(self.down.call_args_list, [call(42, 0, 1, 1173, 278), call(42, 0, 1, *SKILL)])

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_auto_rotates_again_and_obeys_deadline(self, hold):
        frames = [self.with_enemy(frame) for frame in (self.world, self.suisui, self.lucilla)]
        switches = []
        self.task.next_frame.side_effect = lambda: frames[len(switches) % 3]

        def tap(handle, display, finger, x, y):
            if x == 1173:
                switches.append(y)
                if len(switches) == 6:
                    self.clock.side_effect = count(start=91)
            return 0

        self.down.side_effect = tap
        result = self.task.run()
        self.assertEqual(result['Combat result'], 'Timeout')
        self.assertEqual(switches, [278, 186, 186] * 2)
        self.assertEqual(result['Completed rotations'], 1)
        self.assertEqual(result['Confirmed combat inputs'], 24)
        self.assertEqual(self.up.call_count, self.down.call_count)

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_missed_feedback_stops_without_repress(self, hold):
        self.capture.get_frame.return_value = self.world
        self.task.next_frame.return_value = self.world
        with self.assertRaisesRegex(RuntimeError, 'touch unconfirmed'):
            self.task.use_button(MuMuTouch(self.executor), ATTACK, 'hiyuki')
        self.down.assert_called_once()
        self.up.assert_called_once()

    def test_occluded_team_requires_fresh_foreground_check(self):
        blocked = self.world.copy()
        blocked[248:310, 1140:1210] = 0
        self.task.next_frame.side_effect = [blocked, self.world]
        self.assertIs(self.task.combat_frame(), self.world)
        self.assertEqual(self.manager.verify_target.call_count, 2)
        self.down.assert_not_called()

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_attack_feedback_after_release_never_replays(self, hold):
        self.capture.get_frame.return_value = self.world
        self.task.next_frame.side_effect = [self.world, self.feedback]
        self.task.use_button(MuMuTouch(self.executor), ATTACK, 'hiyuki')
        self.down.assert_called_once_with(42, 0, 1, *ATTACK)
        self.up.assert_called_once()
