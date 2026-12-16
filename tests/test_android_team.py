from itertools import count
from pathlib import Path
from unittest.mock import Mock, patch

from src.combat.AndroidRotation import DEFAULT_ROTATION, DEFAULT_TEAM, STRATEGIES
from src.combat.AndroidTeam import ORDER_KEY, TEAM_SLOTS, AndroidTeam, configured_team
from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidAutoCombatTask import AndroidAutoCombatTask
from src.task.AndroidDomainTask import AndroidDomainTask
from src.task.AndroidFarmEchoTask import AndroidFarmEchoTask
from tests.test_android_combat import AndroidCombatCase
from tests.test_android_daily import screenshot


class TestAndroidTeam(AndroidCombatCase):
    task_class = AndroidAutoCombatTask

    def setUp(self):
        super().setUp()
        self.task.config = {**self.task.default_config, 'Practice one rotation': True}
        self.lucilla = screenshot('combat_switched.png')
        self.suisui = self.world.copy()
        self.suisui[248:310, 1140:1210] = self.lucilla[156:218, 1140:1210]
        self.world[400:690, 765:1250] = screenshot('combat_buttons.png')
        self.capture.get_frame.return_value = self.world
        self.enterContext(patch.object(MuMuTouch, 'hold', return_value=None))
        self.enterContext(patch('src.task.AndroidAutoCombatTask.monotonic', side_effect=count(step=0.1)))

    def load_settings(self, folder, settings):
        self.manager.task_folder = folder
        with patch('ok.util.config.read_json_file', return_value=settings), patch('ok.util.config.write_json_file'):
            self.task.load_config()
        self.assertEqual(Path(self.task.config.config_file).parent.name, folder)
        return self.task.config

    def test_old_config_is_migrated_per_instance(self):
        first = self.load_settings('instance1', {'Practice one rotation': True})
        second = self.load_settings('instance2', {ORDER_KEY: '1 → 2 → 3'})
        self.assertTrue(first['Practice one rotation'])
        self.assertFalse(second['Practice one rotation'])
        self.assertEqual(configured_team(first).rotation, ('hiyuki', 'suisui', 'lucilla'))
        self.assertEqual(configured_team(second).rotation, ('hiyuki', 'lucilla', 'suisui'))
        for key in TEAM_SLOTS:
            self.assertEqual(set(self.task.config_type[key]['options']), set(STRATEGIES))

    def test_team_snapshot_distinguishes_slots_from_rotation(self):
        settings = dict(self.task.default_config)
        original = configured_team(settings)
        settings[TEAM_SLOTS[1]] = 'verina'
        settings[ORDER_KEY] = '1 → 2 → 3'
        second = configured_team(settings)
        self.assertEqual(original.slots, DEFAULT_TEAM)
        self.assertEqual(original.rotation, DEFAULT_ROTATION)
        self.assertEqual(second.slots, ('hiyuki', 'verina', 'suisui'))
        self.assertEqual(second.order, (1, 2, 3))
        self.assertEqual(second.rotation, second.slots)
        with self.assertRaises(ValueError):
            AndroidTeam(DEFAULT_TEAM, (True, 3, 2))

    def test_farm_scope_checks_both_teams_without_changing_card(self):
        second = AndroidTeam(('hiyuki', 'verina', 'suisui'), (1, 2, 3))
        frame = screenshot('combat_verina_upper.png')
        for task_class in (AndroidFarmEchoTask, AndroidDomainTask):
            farm = task_class(self.executor, None)
            farm.config = {**farm.default_config, 'Use Liberation': False}
            saved = dict(farm.config)
            self.assertEqual(configured_team(saved), AndroidTeam())
            with self.assertRaisesRegex(RuntimeError, 'visible team'), farm.use_team(second):
                self.assertTrue(farm.ready(frame))
                self.assertEqual(farm.team(frame)[0], 'hiyuki')
                farm.ready(self.world)
            self.assertEqual(farm.config, saved)
            self.assertTrue(farm.ready(self.world))
            self.assertEqual(farm.lineup, AndroidTeam())
            farm.config[TEAM_SLOTS[1]] = 'bad'
            with self.assertRaises(ValueError), farm.use_team():
                self.fail('Broken standalone settings accepted')
            with farm.use_team(second):
                self.assertTrue(farm.ready(frame))
                self.assertFalse(farm.config['Use Liberation'])
            self.assertEqual(farm.config[TEAM_SLOTS[1]], 'bad')
            for invalid in (False, {}, AndroidTeam(DEFAULT_TEAM, (1, 2, 3)), AndroidTeam(second.slots)):
                with self.assertRaises(ValueError), farm.use_team(invalid):
                    self.fail('Unverified farming team accepted')
        self.down.assert_not_called()

    def test_explicit_team_only_applies_to_this_run(self):
        second = AndroidTeam(('hiyuki', 'verina', 'suisui'), (1, 2, 3))
        self.task.next_frame.side_effect = [screenshot('combat_verina_upper.png')] * 2 + [self.suisui]
        saved = dict(self.task.config)
        with self.assertRaisesRegex(RuntimeError, 'visible team'):
            self.task.run(team=second)
        self.down.assert_called_once_with(42, 0, 1, 1173, 186)
        self.up.assert_called_once()
        self.assertEqual(self.task.config, saved)
        self.assertTrue(self.task.ready(self.world))
        self.assertIsNone(self.task.last_frame)

    def test_farm_first_switch_rechecks_hidden_member_every_fight(self):
        second = AndroidTeam(('hiyuki', 'verina', 'suisui'), (1, 2, 3))
        for task_class in (AndroidFarmEchoTask, AndroidDomainTask):
            farm = task_class(self.executor, None)
            farm.sleep = Mock()
            farm.config = {'Use Liberation': False}
            farm.info_set('Confirmed switches', 3)
            farm.info_set('Boss defeats', 1)
            with farm.use_team(second):
                for _ in range(2):
                    self.down.reset_mock()
                    self.up.reset_mock()
                    farm.engaged_at = 1
                    farm.boss_fight = True
                    farm.skipped_inputs = 2
                    farm.previous_drops.add('Echo appeared')
                    farm.initial_boss_highlights = farm.last_boss_highlights = farm.liberation_highlights = self.world
                    # Lucilla is hidden where Verina is expected. Suisui's
                    # arrival exposes her before any attack can be issued.
                    blade = self.transformed()
                    blade[35:61, 442:846] = screenshot('combat_boss.png')
                    farm.next_frame = Mock(side_effect=[blade, blade, self.lucilla, self.suisui])
                    with self.assertRaisesRegex(RuntimeError, 'visible team'):
                        farm.fight(MuMuTouch(self.executor), True)
                    self.down.assert_called_once_with(42, 0, 1, 1173, 278)
                    self.up.assert_called_once()
                    self.assertIsNone(farm.engaged_at)
                    self.assertFalse(farm.boss_fight)
                    self.assertFalse(farm.previous_drops)
                    self.assertIsNone(farm.initial_boss_highlights)
                    self.assertIsNone(farm.last_boss_highlights)
                    self.assertIsNone(farm.liberation_highlights)
                    self.assertEqual(farm.skipped_inputs, 0)
                    self.assertEqual(farm.info['Boss defeats'], 1)
                    self.assertEqual(farm.info['Confirmed switches'], 3)
                    self.assertNotIn('Confirmed combat inputs', farm.info)
            self.assertIsNone(farm.last_frame)

    def test_invalid_selections_never_reach_ipc_even_after_config_load(self):
        invalid = [{TEAM_SLOTS[0]: 'hiyuki'}, {**self.task.default_config, TEAM_SLOTS[1]: 'suisui'}]
        for value in (None, False, 0, {}, [], '', 'unregistered'):
            invalid.append({**self.task.default_config, TEAM_SLOTS[0]: value})
            invalid.append({ORDER_KEY: value})
        invalid.extend([{ORDER_KEY: value} for value in ('1 → 1 → 2', '1 → 3', '1 → 3 → 4')])
        for settings in invalid:
            with self.subTest(settings=settings):
                self.load_settings('invalid', settings)
                with self.assertRaises(ValueError):
                    self.task.run()
        self.task.next_frame.assert_not_called()
        self.down.assert_not_called()

    def test_reordered_team_starts_from_each_member_in_both_directions(self):
        # In-game slots are Suisui, Hiyuki, Lucilla. The live portrait rows
        # change after every switch, independent of that slot numbering.
        frames = [self.suisui, self.world, self.lucilla]
        for order, step, rows in (('1 → 2 → 3', 1, [278, 186, 278]), ('1 → 3 → 2', -1, [186, 278, 186])):
            for start in range(3):
                with self.subTest(order=order, start=start):
                    self.down.reset_mock()
                    self.up.reset_mock()
                    self.task.config.update(zip(TEAM_SLOTS, ('suisui', 'hiyuki', 'lucilla')))
                    self.task.config[ORDER_KEY] = order
                    path = [(start + step * offset) % 3 for offset in range(4)]
                    expected = [rows[index] for index in path[:-1]]
                    self.task.next_frame.return_value = frames[start]
                    switches = []

                    def tap(handle, display, finger, x, y):
                        if x == 1173:
                            switches.append(y)
                            self.task.next_frame.return_value = frames[path[len(switches)]]
                            # Mid-run edits apply only on the next launch.
                            self.task.config[TEAM_SLOTS[0]] = 'hiyuki'
                        return 0

                    self.down.side_effect = tap
                    report = self.task.run()
                    self.assertEqual(switches, expected)
                    self.assertEqual(report['Completed rotations'], 1)
                    self.assertEqual(report['Confirmed combat inputs'], 14)
                    self.assertEqual(report['Confirmed switches'], 3)
                    self.assertEqual(self.up.call_count, self.down.call_count)

    def transformed(self):
        frame = self.lucilla.copy()
        blade = screenshot('combat_transformed.png')
        height, width = blade.shape[:2]
        frame[525:525 + height, 985:985 + width] = blade
        return frame

    def test_locked_hidden_member_times_out_without_input(self):
        self.task.combat_seconds = 2
        self.task.next_frame.return_value = self.transformed()
        # Even when the user selected Verina instead of Lucilla, the visible
        # reserves cannot rule out that Lucilla is still on the field.
        for hidden in ('lucilla', 'verina'):
            with self.subTest(hidden=hidden):
                self.task.config[TEAM_SLOTS[1]] = hidden
                result = self.task.run()
                self.assertEqual(result['Combat result'], 'Timeout')
                self.assertEqual(result['Completed rotations'], 0)
        self.down.assert_not_called()

    def test_form_clears_then_switches_using_latest_row_without_attacking(self):
        blade = self.transformed()
        swapped = self.lucilla.copy()
        swapped[156:218, 1140:1210] = self.lucilla[248:310, 1140:1210]
        swapped[248:310, 1140:1210] = self.lucilla[156:218, 1140:1210]
        self.task.next_frame.side_effect = [blade] * 3 + [swapped] * 7
        with self.assertRaisesRegex(RuntimeError, 'switch unconfirmed'):
            self.task.run()
        self.down.assert_called_once_with(42, 0, 1, 1173, 278)
        self.up.assert_called_once()

    def test_first_switch_reveals_wrong_hidden_character_after_occlusion(self):
        # Both teams show the same two reserves initially. Only the first
        # switch exposes Hiyuki where the configured third member should be.
        self.task.config[TEAM_SLOTS[0]] = 'verina'
        blocked = self.suisui.copy()
        blocked[245:315, 1140:1210] = 0
        self.task.next_frame.side_effect = [self.world, self.world, blocked, self.suisui]
        with self.assertRaisesRegex(RuntimeError, 'visible team'):
            self.task.run()
        self.assertEqual(self.task.info['Confirmed switches'], 0)
        self.assertEqual(self.task.info['Confirmed combat inputs'], 0)
        self.down.assert_called_once_with(42, 0, 1, 1173, 278)
        self.up.assert_called_once()

    def test_ambiguous_portrait_including_outsider_does_not_prove_a_team(self):
        find = self.task.find_one

        def match(name, **kwargs):
            if name == 'team_verina':
                return True
            return find(name, **kwargs)

        with patch.object(self.task, 'find_one', match):
            self.assertIsNone(self.task.team(self.world))

    def test_first_switch_to_wrong_teammate_does_not_start_attacking(self):
        self.task.next_frame.side_effect = [self.world, self.world, self.lucilla]
        with self.assertRaisesRegex(RuntimeError, 'Unexpected team'):
            self.task.run()
        self.down.assert_called_once_with(42, 0, 1, 1173, 278)
        self.up.assert_called_once()
        self.assertEqual(self.task.info['Confirmed switches'], 0)
