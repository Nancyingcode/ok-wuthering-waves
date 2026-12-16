from itertools import count
from unittest.mock import Mock, call, patch

from src.combat.AndroidRotation import ATTACK, ECHO, LIBERATION, SKILL, STRATEGIES, skill_cooldown
from src.combat.AndroidTeam import ORDER_KEY, TEAM_SLOTS, configured_team
from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidAutoCombatTask import AndroidAutoCombatTask, visible_hp, zero_hp
from tests.test_android_combat import AndroidCombatCase
from tests.test_android_daily import screenshot


class TestAndroidSecondTeam(AndroidCombatCase):
    task_class = AndroidAutoCombatTask

    def setUp(self):
        super().setUp()
        self.task.config = dict(zip(TEAM_SLOTS, ('hiyuki', 'verina', 'suisui')))
        self.task.config['Practice one rotation'] = True
        self.task.screenshot = Mock()
        self.frames = {
            'hiyuki': screenshot('combat_verina_upper.png'),
            'verina': screenshot('combat_verina_ready.png'),
            'suisui': screenshot('combat_verina_suisui.png'),
        }
        feedback = self.world.copy()
        feedback[400:690, 765:1250] = screenshot('combat_buttons.png')
        self.capture.get_frame.return_value = feedback
        self.enterContext(patch.object(MuMuTouch, 'hold', return_value=None))
        self.enterContext(patch('src.task.AndroidAutoCombatTask.monotonic', side_effect=count(step=0.1)))

    def test_skill_and_liberation(self):
        ready = self.frames['verina']
        cooling = ready.copy()
        cooling[593:681, 868:956] = screenshot('combat_verina_cooldown.png')
        strategy = STRATEGIES['verina']
        self.assertFalse(skill_cooldown(ready))
        self.assertEqual(strategy.action(ready, (SKILL,), 0, False).button, SKILL)
        self.assertTrue(skill_cooldown(cooling))
        self.assertIsNone(strategy.action(cooling, (SKILL,), 0, False))
        self.assertEqual(strategy.action(ready, (LIBERATION,), 0, False).button, LIBERATION)
        self.assertIsNone(strategy.action(ready, (LIBERATION,), 0, True))

    def test_liberation_ends_encounter_without_repeating(self):
        self.task.config.update({'Practice one rotation': False, ORDER_KEY: '1 → 2 → 3'})
        start = self.frames['hiyuki']
        active = self.frames['verina']
        end = active.copy()
        boss = screenshot('combat_boss.png')
        start[35:61, 442:846] = boss
        active[35:61, 442:846] = boss
        end[525:623, 780:878] = screenshot('combat_verina_spent.png')
        end[380:470, :1000] = screenshot('combat_result.png')[380:470, :1000]
        # Keep the boss visible until the cast. The new drop must still
        # be present after two samples confirming the spent liberation.
        self.task.next_frame.side_effect = [start] * 3 + [active] * 4 + [end] * 4
        result = self.task.run()
        self.assertEqual(result['Combat result'], 'Victory')
        self.assertEqual(result['Confirmed liberations'], 1)
        self.assertEqual(result['Completed rotations'], 0)
        self.assertEqual([tap.args[3:] for tap in self.down.call_args_list], [(1173, 186), SKILL, ECHO, LIBERATION])
        self.assertEqual(self.up.call_count, self.down.call_count)

    def test_five_digit_hp_limit(self):
        frame = self.frames['verina']
        self.assertFalse(zero_hp(frame))
        # Verina's maximum HP has five digits. Reuse the existing 0/16187
        # sample and its own leading 1 to distinguish 10/ from 0/.
        frame[672:690, 524:744] = screenshot('combat_zero2.png')
        self.assertTrue(zero_hp(frame))
        frame[676:685, 603:610] = frame[676:685, 621:628]
        self.assertFalse(zero_hp(frame))

    def test_verina_hit_on_last_retry_sample_while_skill_is_cooling(self):
        self.enterContext(self.task.use_team(configured_team(self.task.config)))
        self.task.engaged_at = 1
        self.task.info_set('Confirmed switches', 1)
        ready = self.frames['verina']
        ready[35:61, 442:846] = screenshot('combat_boss.png')
        hit = ready.copy()
        ready[470:685, 570:954] = screenshot('combat_switch_echo_ready.png')
        hit[470:685, 570:954] = screenshot('combat_switch_echo_hit.png')
        self.assertTrue(skill_cooldown(ready) and skill_cooldown(hit))
        self.assertLess(visible_hp(ready) - visible_hp(hit), 5)
        slot = self.task.team(ready)[1]['suisui']
        # The sixth sample invalidates all five previous stable frames.
        # A delayed switch during recovery must not consume the retry.
        self.task.next_frame.side_effect = [ready] * 5 + [hit, hit, ready, ready, self.frames['suisui']]
        self.task.change_character(MuMuTouch(self.executor), slot, 'verina', 'suisui', 90, False)
        self.assertEqual(self.task.info['Confirmed switches'], 2)
        self.down.assert_called_once()
        self.up.assert_called_once()

    def test_portrait_outline_offset_and_occlusion(self):
        self.enterContext(self.task.use_team(configured_team(self.task.config)))
        frame = self.frames['hiyuki']
        frame[145:320, 1110:1220] = screenshot('combat_verina_intro.png')
        self.assertEqual(self.task.team(frame), ('hiyuki', {'verina': 0, 'suisui': 1}))
        frame[145:320, 1110:1220] = screenshot('combat_verina_lower.png')
        expected = 'hiyuki', {'suisui': 0, 'verina': 1}
        self.assertEqual(self.task.team(frame), expected)
        # These samples have the left-shifted HUD. Return to the default x position.
        frame[145:320, 1130:1240] = frame[145:320, 1110:1220].copy()
        self.assertEqual(self.task.team(frame), expected)
        empty = frame.copy()
        empty[306:310, 1121:1204] = 0
        self.assertIsNone(self.task.team(empty))
        frame[250:305, 1125:1205] = 255
        self.assertIsNone(self.task.team(frame))

    def test_unselected_verina_blocks_first_attack(self):
        self.task.config = {'Practice one rotation': True}
        # Verina and Lucilla have the same reserves. The outgoing portrait
        # exposes the mismatch only after switching to Hiyuki.
        self.task.next_frame.side_effect = [self.frames['verina']] * 2 + [self.frames['hiyuki']]
        with self.assertRaisesRegex(RuntimeError, 'visible team'):
            self.task.run()
        self.down.assert_called_once_with(42, 0, 1, 1173, 278)
        self.up.assert_called_once_with(42, 0, 1)

    def test_practice_from_each_start(self):
        frames = [self.frames[name] for name in ('hiyuki', 'verina', 'suisui')]
        actions = [[SKILL, ECHO] + [ATTACK] * n for n in (6, 3, 2)]
        for order, step, rows in (('1 → 2 → 3', 1, [186, 186, 278]), ('1 → 3 → 2', -1, [278, 278, 186])):
            for start in range(3):
                with self.subTest(order=order, start=start):
                    self.down.reset_mock()
                    self.up.reset_mock()
                    self.task.config[ORDER_KEY] = order
                    path = [(start + step * offset) % 3 for offset in range(4)]
                    self.task.next_frame.return_value = frames[start]
                    switched = iter(frames[index] for index in path[1:])

                    def tap(handle, display, finger, x, y):
                        if x == 1173:
                            self.task.next_frame.return_value = next(switched)
                        return 0

                    self.down.side_effect = tap
                    report = self.task.run()
                    expected = []
                    for active, target in zip(path, path[1:]):
                        expected.append((1173, rows[active]))
                        expected.extend(actions[target])
                    self.assertEqual([tap.args[3:] for tap in self.down.call_args_list], expected)
                    self.assertEqual(self.up.call_args_list, [call(42, 0, 1)] * len(expected))
                    self.assertEqual(report['Combat result'], 'Practice complete')
                    self.assertEqual(report['Confirmed switches'], 3)
                    self.assertEqual(report['Confirmed combat inputs'], 17)
                    self.assertEqual(report['Completed rotations'], 1)
