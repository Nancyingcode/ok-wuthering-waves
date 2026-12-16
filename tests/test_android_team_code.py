import json
import tempfile
import zipfile
from itertools import count
from pathlib import Path
from unittest.mock import Mock, patch

from ok import Config

from custom_teams.android_cloud.build import SOURCE, build
from src.char.CustomCharLoader import (CloudTeam, TeamPlatform, create_custom_team, export_custom_team,
                                       get_team_char_file, get_team_code_mode, get_team_key, import_custom_team,
                                       inspect_team_archive, list_custom_teams, read_team_manifest,
                                       save_team_code_as_import, switch_all_teams_code_mode, switch_team_code_mode,
                                       write_team_manifest)
from src.combat.AndroidRotation import ATTACK, ECHO, SKILL
from src.combat.AndroidTeam import ORDER_KEY, TEAM_SLOTS
from src.combat.MuMuTouch import MuMuTouch
from src.combat.android_char import load_characters
from src.task.AndroidAutoCombatTask import AndroidAutoCombatTask
from src.task.AndroidFarmEchoTask import AndroidFarmEchoTask
from src.task.AndroidResidentCombatTask import AndroidResidentCombatTask
from tests.test_android_combat import AndroidCombatCase
from tests.test_android_daily import screenshot


class TestCloudTeamCode(AndroidCombatCase):
    task_class = AndroidAutoCombatTask

    def setUp(self):
        super().setUp()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Config, 'config_folder', str(self.root)))
        self.enterContext(patch.object(MuMuTouch, 'hold', return_value=None))
        self.enterContext(patch('src.task.AndroidAutoCombatTask.monotonic', side_effect=count(step=0.01)))
        self.task.config = {**self.task.default_config, 'Practice one rotation': True,
                            'Use cloud Android team code': True}
        self.task.screenshot = Mock()
        self.world[400:690, 765:1250] = screenshot('combat_buttons.png')
        self.capture.get_frame.return_value = self.world
        self.task.next_frame.return_value = self.world
        self.lucilla = screenshot('combat_switched.png')
        self.suisui = screenshot('combat_touch.png')
        self.suisui[248:310, 1140:1210] = self.lucilla[156:218, 1140:1210]
        self.team = self.install('Lucilla')

    def install(self, support):
        archive = build(SOURCE / f'Hiyuki_{support}_Suisui', self.root)
        info = inspect_team_archive(archive)
        import_custom_team(info)
        return info['team']

    def replay(self, *frames):
        switched = iter(frames)

        def tap(handle, display, finger, x, y):
            if x == 1173:
                self.task.next_frame.return_value = next(switched)
            return 0

        self.down.side_effect = tap
        report = self.task.run()
        self.assertEqual(report['Combat result'], 'Practice complete')
        self.assertEqual(report['Confirmed switches'], len(frames))
        self.assertEqual(report['Confirmed liberations'], 0)
        self.assertEqual(report['Completed rotations'], 1)
        self.assertEqual(self.down.call_count, self.up.call_count)
        return [tap.args[3:] for tap in self.down.call_args_list]

    def test_default_archive_reproduces_original_practice(self):
        taps = self.replay(self.suisui, self.lucilla, self.world)
        self.assertEqual(taps, [(1173, 278), SKILL, ECHO, ATTACK, ATTACK,
                                (1173, 186), SKILL, ECHO, ATTACK, ATTACK, (1173, 186)] + [ATTACK] * 6)

    def test_verina_support_opening_then_normal_loop(self):
        self.install('Verina')
        self.task.config.update({TEAM_SLOTS[1]: 'verina', ORDER_KEY: '1 → 2 → 3'})
        start = screenshot('combat_verina_upper.png')
        self.task.next_frame.return_value = start
        taps = self.replay(screenshot('combat_verina_ready.png'), screenshot('combat_verina_suisui.png'), start)
        self.assertEqual(taps, [(1173, 186), SKILL, ECHO, (1173, 186), SKILL, ECHO, ATTACK, ATTACK,
                                (1173, 278), SKILL, ECHO] + [ATTACK] * 6)
        actions = Mock()
        with load_characters(('hiyuki', 'verina', 'suisui'), actions) as members:
            members['suisui'].do_perform()
            actions.reset_mock()
            members['verina'].do_perform()
            self.assertEqual([c.args[1] for c in actions.call_args_list].count('attack'), 3)

    def test_single_encounter_uses_existing_victory_evidence(self):
        self.install('Verina')
        self.task.config.update({TEAM_SLOTS[1]: 'verina', ORDER_KEY: '1 → 2 → 3',
                                 'Practice one rotation': False})
        start = screenshot('combat_verina_upper.png')
        active = screenshot('combat_verina_ready.png')
        end = active.copy()
        start[35:61, 442:846] = active[35:61, 442:846] = screenshot('combat_boss.png')
        end[525:623, 780:878] = screenshot('combat_verina_spent.png')
        end[380:470, :1000] = screenshot('combat_result.png')[380:470, :1000]
        self.task.next_frame.side_effect = [start] * 3 + [active] * 4 + [end] * 4
        result = self.task.run()
        self.assertEqual(result['Combat result'], 'Victory')
        self.assertEqual(result['Confirmed liberations'], 1)
        self.assertEqual(self.down.call_count, self.up.call_count)

    def test_deadline_stops_long_combo_and_runs_cleanup(self):
        source = get_team_char_file(self.team, 'Suisui').read_text()
        source = source.replace('super().do_perform()', 'self.normal_attack(100)')
        save_team_code_as_import(self.team, {'Suisui': source})
        self.task.next_frame.return_value = self.world

        def switch(*args):
            self.task.next_frame.return_value = self.suisui
            return 0

        self.down.side_effect = switch
        with patch('src.task.AndroidAutoCombatTask.monotonic', side_effect=count(step=2)):
            result = self.task.run()
        self.assertEqual(result['Combat result'], 'Timeout')
        self.assertEqual(self.down.call_count, self.up.call_count)
        self.assertLess(self.down.call_count, 100)

    def test_shared_coordinator_recovery_and_short_switches(self):
        # One role owns the state machine. Other roles delegate their turns
        # to it, including a repeated short visit before returning to Hiyuki.
        codes = {}
        for name in self.team:
            codes[name] = f"""from src.combat.android_char.BaseChar import BaseChar

class {name}(BaseChar):
    def do_perform(self):
        self.team['hiyuki'].coordinate(self)
"""
        codes['Hiyuki'] += """
    def coordinate(self, member):
        if 'axis' not in self.state:
            self.state['axis'] = Rotation()
        self.state['axis'].step(member)

class Rotation:
    def __init__(self):
        self.phase = 'open'

    def step(self, member):
        if self.phase == 'open':
            member.click_echo()
            self.phase = 'check'
            member.switch_next_char('lucilla')
        elif self.phase == 'check' and not member.is_con_full():
            self.phase = 'recover'
            member.switch_next_char('suisui')
        elif self.phase == 'recover':
            self.phase = 'loop'
            member.switch_next_char('hiyuki')
        else:
            member.normal_attack()
            member.switch_next_char()
"""
        save_team_code_as_import(self.team, codes)
        taps = self.replay(self.suisui, self.lucilla, self.suisui, self.world)
        self.assertEqual(taps, [(1173, 278), ECHO, (1173, 186), (1173, 278), (1173, 278), ATTACK])

    def test_first_switch_exposes_wrong_hidden_role(self):
        self.task.config[TEAM_SLOTS[0]] = 'verina'
        create_custom_team(CloudTeam(('Verina', 'Lucilla', 'Suisui')))
        self.task.next_frame.side_effect = [self.world] * 2 + [self.suisui]
        with self.assertRaisesRegex(RuntimeError, 'visible team'):
            self.task.run()
        self.down.assert_called_once_with(42, 0, 1, 1173, 278)
        self.up.assert_called_once()
        self.assertEqual(self.task.info['Confirmed combat inputs'], 0)

    def test_failed_switch_does_not_repeat_previous_turn(self):
        self.down.side_effect = lambda *args: setattr(self.task.next_frame, 'return_value', self.suisui) or 0
        with self.assertRaisesRegex(RuntimeError, 'switch unconfirmed'):
            self.task.run()
        self.assertEqual([tap.args[3:] for tap in self.down.call_args_list],
                         [(1173, 278), SKILL, ECHO, ATTACK, ATTACK, (1173, 186)])
        self.assertEqual(self.down.call_count, self.up.call_count)

    def test_exception_releases_touch_and_clears_state(self):
        marker = self.root / 'cleanup'
        code = get_team_char_file(self.team, 'Suisui').read_text()
        code += f"""
    def on_combat_end(self):
        from pathlib import Path
        Path({str(marker)!r}).touch()
"""
        save_team_code_as_import(self.team, {'Suisui': code})
        self.task.next_frame.side_effect = [self.world] * 2 + [self.suisui] * 2
        self.capture.get_frame.side_effect = RuntimeError('capture interrupted')
        with self.assertRaisesRegex(RuntimeError, 'capture interrupted'):
            self.task.run()
        self.assertTrue(marker.exists())
        self.assertEqual(self.down.call_count, 2)
        self.assertEqual(self.down.call_count, self.up.call_count)
        self.assertIsNone(self.task._run_team)

    def test_platform_version_members_and_base_rejected_before_touch(self):
        self.task.config['Practice one rotation'] = False
        self.task.prepare_touch = Mock()
        manifest = read_team_manifest(self.team)
        for key, value in [('platform', 'pc'), ('client', 'native'), ('api_version', True),
                           ('schema_version', 3), ('team', ['Hiyuki', 'Verina', 'Suisui']), ('version', '')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                write_team_manifest(self.team, {**manifest, key: value})
                self.task.run()
        write_team_manifest(self.team, manifest)
        original = get_team_char_file(self.team, 'Hiyuki').read_text()
        with self.assertRaises(ValueError):
            save_team_code_as_import(self.team, {'Hiyuki': original.replace('combat.android_char', 'char')})
        self.assertEqual(original, get_team_char_file(self.team, 'Hiyuki').read_text())
        save_team_code_as_import(self.team, {'Hiyuki': original.replace('1.0.0', '1.0.1')})
        with self.assertRaisesRegex(ValueError, 'PACKAGE_ID'):
            self.task.run()
        self.task.prepare_touch.assert_not_called()
        self.down.assert_not_called()

    def test_shared_module_version_and_mismatched_member(self):
        codes = {name: f"""from src.combat.android_char.{name} import {name} as Builtin

PACKAGE_ID = 'rotation-v1'

class {name}(Builtin):
    pass
""" for name in self.team}
        save_team_code_as_import(self.team, codes)
        with load_characters(self.task.lineup.slots, Mock()) as members:
            self.assertEqual(members['hiyuki'].PACKAGE_ID, 'rotation-v1')
        save_team_code_as_import(self.team, {'Suisui': codes['Suisui'].replace('v1', 'v2')})
        with self.assertRaisesRegex(ValueError, 'PACKAGE_ID'):
            self.task.run()
        self.down.assert_not_called()

    def test_runtime_class_rebinding_fails_before_controller_setup(self):
        source = get_team_char_file(self.team, 'Suisui').read_text()
        save_team_code_as_import(self.team, {'Suisui': source + '\nSuisui = object\n'})
        self.task.config['Practice one rotation'] = False
        self.task.prepare_touch = Mock()
        with self.assertRaisesRegex(ValueError, 'invalid Android character class'):
            self.task.run()
        self.task.prepare_touch.assert_not_called()
        self.down.assert_not_called()

    def test_preview_is_static_and_old_pc_importer_rejects_cloud_marker(self):
        source = get_team_char_file(self.team, 'Suisui').read_text()
        save_team_code_as_import(self.team, {'Suisui': "raise RuntimeError('run only')\n" + source})
        path = export_custom_team(self.team, self.root, 'team', 'test', 'author', '1.0')
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(len(archive.namelist()), 4)
            self.assertIsInstance(json.loads(archive.read('team.json'))['team'], list)
        import_custom_team(inspect_team_archive(path))
        with self.assertRaisesRegex(RuntimeError, 'run only'):
            self.task.run()
        self.down.assert_not_called()

    def test_pc_and_cloud_same_team_are_independent(self):
        pc = tuple(self.team)
        create_custom_team(pc)
        save_team_code_as_import(pc, {})
        self.assertEqual(list_custom_teams(), [pc])
        self.assertEqual(list_custom_teams(TeamPlatform.CLOUD_ANDROID), [self.team])
        self.assertNotEqual(get_team_key(pc), get_team_key(self.team))
        switch_all_teams_code_mode('builtin', TeamPlatform.CLOUD_ANDROID)
        self.assertEqual(get_team_code_mode(pc), 'import')
        self.assertEqual(get_team_code_mode(self.team), 'builtin')
        switch_team_code_mode(self.team, 'import')
        self.assertIn('PACKAGE_ID', get_team_char_file(self.team, 'Hiyuki').read_text())

    def test_non_cloud_and_other_tasks(self):
        for cls in (AndroidResidentCombatTask, AndroidFarmEchoTask):
            self.assertNotIn('Use cloud Android team code', cls(self.executor, None).default_config)
        self.executor.config['client'] = 'native'
        with self.assertRaisesRegex(ValueError, 'cloud Android'):
            self.task.run()
        self.down.assert_not_called()

    def test_snapshot_does_not_reuse_classes_or_state(self):
        slots = self.task.lineup.slots
        with load_characters(slots, Mock()) as members:
            first = members['hiyuki']
            first.state['phase'] = 'recovery'
            switch_team_code_mode(self.team, 'builtin')
            self.assertTrue(first.PACKAGE_ID)
        self.assertFalse(first.state)
        with load_characters(slots, Mock()) as members:
            self.assertIsNone(members['hiyuki'].PACKAGE_ID)
            self.assertFalse(members['hiyuki'].state)
