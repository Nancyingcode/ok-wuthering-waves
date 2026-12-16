from itertools import count
from unittest.mock import Mock, call, patch

import cv2

from src.combat.AndroidEnergy import DODGE, Energy
from src.combat.AndroidRotation import ATTACK, ECHO, LIBERATION, SKILL, STRATEGIES
from src.combat.AndroidTeam import AndroidTeam
from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidAutoCombatTask import AndroidAutoCombatTask, AndroidFarmCombatTask, CombatInputUnconfirmed, CombatStop
from src.task.AndroidDomainTask import AndroidDomainTask
from src.task.AndroidFarmEchoTask import AndroidFarmEchoTask
from tests.test_android_combat import AndroidCombatCase
from tests.test_android_daily import screenshot
from tests.test_android_energy import energy_frame


class TestAndroidEnergyCombat(AndroidCombatCase):
    task_class = AndroidAutoCombatTask

    def setUp(self):
        super().setUp()
        self.task.config = {}
        self.task.screenshot = Mock()
        self.touch = MuMuTouch(self.executor)
        self.hold = self.enterContext(patch.object(MuMuTouch, 'hold'))
        self.clock = self.enterContext(patch('src.task.AndroidAutoCombatTask.monotonic', side_effect=count(step=0.1)))
        self.lucilla = screenshot('combat_switched.png')
        self.suisui = self.world.copy()
        self.suisui[248:310, 1140:1210] = self.lucilla[156:218, 1140:1210]
        self.feedback = self.world.copy()
        self.feedback[400:690, 765:1250] = screenshot('combat_buttons.png')
        self.capture.get_frame.return_value = self.feedback

    def test_intro_switch_with_recorded_team_and_energy_indicators(self):
        for member, outgoing, slot in (('lucilla', 'lucilla', 1), ('verina', 'suisui', 0)):
            team = AndroidTeam(('hiyuki', member, 'suisui'))
            with self.subTest(member=member), self.task.use_team(team):
                self.task.info_clear()
                before = energy_frame(member + '_before', self.world)
                after = energy_frame(member + '_after', self.world)
                active, slots = self.task.team(before)
                self.assertEqual((active, slots['hiyuki']), (outgoing, slot))
                self.task.next_frame.return_value = after
                self.task.change_character(self.touch, slot, active, 'hiyuki', 90, False, before=before)
                self.assertEqual(self.task.info['Confirmed intros'], 1)
                self.assertEqual(self.task.info['Intro opportunities'], 1)
                self.assertFalse(self.touch.active)

    def test_intro_requires_both_preconditions_and_post_switch_evidence(self):
        full, low, unknown = Energy.READY, Energy.NOT_READY, Energy.UNKNOWN
        for gauge, target, after, upper, lower, opportunities, confirmed in (
                (full, full, low, low, low, 1, 1),
                (unknown, full, low, low, low, 0, 0),
                (low, full, low, low, low, 0, 0),
                (full, unknown, low, low, low, 0, 0),
                (full, low, low, low, low, 0, 0),
                (full, full, unknown, low, low, 1, 0),
                (full, full, full, low, low, 1, 0),
                (full, full, low, unknown, low, 1, 0),
                (full, full, low, low, full, 1, 0)):
            with self.subTest(gauge=gauge, target=target, after=after, upper=upper, lower=lower):
                self.task.info_clear()
                self.task.next_frame.side_effect = [None, self.suisui]

                def prompt(frame, slot):
                    if frame is self.world:
                        self.assertEqual(slot, 1)
                        return target
                    return (upper, lower)[slot]

                with patch('src.task.AndroidAutoCombatTask.concerto', side_effect=[gauge, after]), \
                        patch('src.task.AndroidAutoCombatTask.intro_prompt', side_effect=prompt):
                    self.task.change_character(self.touch, 1, 'hiyuki', 'suisui', 90, False, before=self.world)
                self.assertEqual(self.task.info['Confirmed switches'], 1)
                self.assertEqual(self.task.info.get('Intro opportunities', 0), opportunities)
                self.assertEqual(self.task.info.get('Confirmed intros', 0), confirmed)

    def test_failed_switch_discards_first_intro_candidate(self):
        self.world[35:61, 442:846] = screenshot('combat_boss.png')
        self.task.next_frame.side_effect = [self.world] * 6 + [self.suisui]
        with patch('src.task.AndroidAutoCombatTask.concerto', side_effect=[Energy.READY, Energy.NOT_READY]), \
                patch('src.task.AndroidAutoCombatTask.intro_prompt', return_value=Energy.READY):
            self.task.change_character(self.touch, 1, 'hiyuki', 'suisui', 90, False, before=self.world)
        self.assertEqual(self.down.call_count, 2)
        self.assertEqual(self.task.info['Confirmed switches'], 1)
        self.assertNotIn('Confirmed intros', self.task.info)
        self.assertNotIn('Intro opportunities', self.task.info)

    def test_lit_liberation_skipped_on_unknown_or_partial_energy(self):
        self.suisui[525:622, 780:878] = screenshot('combat_liberation.png')
        for frame in (self.world, self.suisui):
            frame[35:61, 442:846] = screenshot('combat_boss.png')
        for state in (Energy.UNKNOWN, Energy.NOT_READY):
            with self.subTest(state=state), patch('src.task.AndroidAutoCombatTask.resonance', return_value=state):
                self.clock.side_effect = count(step=0.1)
                self.task.next_frame.side_effect = [self.world] * 3 + [self.suisui] * 4 + [None] * 60
                with self.assertRaisesRegex(RuntimeError, 'default combat touch layout'):
                    self.task.run()
                self.assertEqual(self.task.report['Confirmed liberations'], 0)
                self.assertNotIn(call(42, 0, 1, *LIBERATION), self.down.call_args_list)
        self.assertIsNone(STRATEGIES['suisui'].action(self.world, (LIBERATION,), 0, False, resonance_ready=True))

    def test_echo_timer_under_glare_must_be_new_and_persist(self):
        strip = screenshot('combat_echo_glare.png')
        before, first, second = (self.suisui.copy() for _ in range(3))
        for index, frame in enumerate((before, first, second)):
            frame[473:553, 872:952] = strip[:, index * 80:(index + 1) * 80]
        for initial, following in ((first, second), (before, before)):
            self.capture.get_frame.side_effect = [before, first]
            self.task.next_frame.return_value = following
            with self.assertRaises(CombatInputUnconfirmed):
                self.task.use_button(self.touch, ECHO, 'suisui', before=initial, deadline=90)
            self.assertNotIn('Confirmed combat inputs', self.task.info)
        self.capture.get_frame.side_effect = [before, first]
        self.task.next_frame.return_value = second
        self.task.use_button(self.touch, ECHO, 'suisui', before=before, deadline=90)
        self.assertEqual(self.task.info['Confirmed combat inputs'], 1)
        self.assertEqual(self.down.call_count, 3)
        self.assertEqual(self.up.call_count, 3)

    def test_unknown_after_cast_is_not_spent_energy(self):
        self.task.next_frame.return_value = self.suisui
        with patch('src.task.AndroidAutoCombatTask.resonance', side_effect=[Energy.UNKNOWN] * 2 + [Energy.NOT_READY] * 2):
            self.task.cast_liberation(self.touch, 'suisui', 90)
        self.assertEqual(self.task.next_frame.call_count, 4)
        self.assertEqual(self.task.info['Confirmed liberations'], 1)
        self.down.assert_called_once()

    def test_finisher_recovers_after_eight_seconds_within_combat_deadline(self):
        for deadline, expected in ((90, 1), (8.5, 0)):
            with self.subTest(deadline=deadline):
                self.task.info_clear()
                self.clock.side_effect = [0, 0, 7.9, 8.4, 8.7, 8.7]
                self.task.next_frame.side_effect = [None, self.world, self.world]
                self.task.cast_liberation(self.touch, 'hiyuki', deadline, finisher=True)
                self.assertEqual(self.task.info.get('Confirmed liberations', 0), expected)
                self.assertFalse(self.touch.active)

    def test_new_boss_reward_can_confirm_victory_without_proving_liberation(self):
        self.task.boss_fight = True
        self.task.engaged_at = 1
        end = self.suisui.copy()
        end[380:470, :1000] = screenshot('combat_result.png')[380:470, :1000]
        for first, casts in ((Energy.UNKNOWN, 0), (Energy.NOT_READY, 1)):
            with self.subTest(first=first):
                self.task.info_clear()
                self.down.reset_mock()
                self.task.next_frame.side_effect = [None, end, end]
                with patch('src.task.AndroidAutoCombatTask.resonance', side_effect=[first, Energy.NOT_READY]), \
                        self.assertRaisesRegex(CombatStop, 'Boss reward appeared') as stop:
                    self.task.cast_liberation(self.touch, 'suisui', 90)
                self.assertEqual(stop.exception.outcome, 'Victory')
                self.assertEqual(self.task.info.get('Confirmed combat inputs', 0), casts)
                self.assertEqual(self.task.info.get('Confirmed liberations', 0), casts)
                self.down.assert_called_once()
                self.assertFalse(self.touch.active)

    def test_cast_does_not_accept_old_or_interrupted_reward_before_deadline(self):
        self.task.boss_fight = True
        self.task.engaged_at = 1
        end = self.suisui.copy()
        end[380:470, :1000] = screenshot('combat_result.png')[380:470, :1000]
        enemy = end.copy()
        enemy[35:61, 442:846] = screenshot('combat_boss.png')
        for label, middle, previous in (('occlusion', None, set()), ('target', enemy, set()),
                                        ('missing', self.suisui, set()), ('old', end, {'Boss reward appeared'})):
            with self.subTest(label=label), patch('src.task.AndroidAutoCombatTask.resonance', return_value=Energy.UNKNOWN):
                self.task.previous_drops = previous
                self.clock.side_effect = count(step=0.2)
                self.task.next_frame.reset_mock()
                self.task.next_frame.side_effect = [end, middle, end, end]
                self.task.cast_liberation(self.touch, 'suisui', 1)
                self.assertEqual(self.task.next_frame.call_count, 3)
                self.assertNotIn('Confirmed combat inputs', self.task.info)
                self.assertNotIn('Confirmed liberations', self.task.info)

    def test_late_transformation_finishes_before_next_switch(self):
        self.task.config = {'Practice one rotation': True}
        blade = self.lucilla.copy()
        crop = screenshot('combat_transformed.png')
        h, w = crop.shape[:2]
        blade[525:525 + h, 985:985 + w] = crop
        self.task.next_frame.side_effect = ([self.suisui] * 2 + [self.lucilla] * 5 + [blade, blade, self.lucilla]
                                            + [self.world] * 10 + [self.suisui] * 6)
        result = self.task.run()
        self.assertEqual(result['Confirmed form attacks'], 2)
        self.assertEqual(result['Confirmed heavy attacks'], 0)
        self.assertEqual(result['Confirmed switches'], 3)
        self.assertEqual([args.args[3:] for args in self.down.call_args_list][3:8], [ATTACK] * 4 + [(1173, 186)])
        self.assertEqual(self.up.call_count, self.down.call_count)

    def test_locked_finisher_blocks_practice_switch_and_combat_attacks(self):
        self.world[35:61, 442:846] = screenshot('combat_boss.png')
        locked = self.world.copy()
        crop = screenshot('combat_switch_locked.png')
        h, w = crop.shape[:2]
        locked[525:525 + h, 780:780 + w] = crop
        self.task.next_frame.side_effect = [locked, self.world, locked, self.world, self.world]
        practice, _ = self.task.action_frame('hiyuki', 90, True, switching=True)
        combat, _ = self.task.action_frame('hiyuki', 90, False)
        self.assertIs(practice, self.world)
        self.assertIs(combat, self.world)
        self.assertEqual(self.task.next_frame.call_count, 5)
        self.down.assert_not_called()

    def test_persistent_heavy_prompt_survives_switch_until_it_clears(self):
        self.task.config = {'Use Liberation': False}
        self.task.prepare_touch = Mock(return_value=self.lucilla)
        self.clock.side_effect = count(step=0.1)
        prompt = self.feedback.copy()
        crop = screenshot('combat_heavy.png')
        h, w = crop.shape[:2]
        prompt[489:489 + h, 941:941 + w] = crop
        prompt[35:61, 442:846] = screenshot('combat_boss.png')
        # The long prompt lasts through the first two visits. On the third
        # visit it is absent during the skill, then appears again.
        rotation = [prompt] * 4 + [self.suisui] * 5 + [self.lucilla] * 5
        # The second visit still has six normal attacks in place of a
        # repeated charge. Only the original interrupted chain is incomplete.
        frames = [self.lucilla] + rotation + [prompt] * 5 + rotation + [self.feedback, prompt, prompt]
        states = [(frame, self.task.team(frame)[1]) for frame in frames]
        self.task.action_frame = Mock(side_effect=states + [None])
        switched = iter([prompt, self.suisui, self.lucilla] * 2 + [prompt])

        def tap(handle, display, finger, x, y):
            if x == 1173:
                self.task.next_frame.return_value = next(switched)
            return 0

        self.down.side_effect = tap
        report = self.task.run()
        self.assertEqual(report['Confirmed switches'], 7)
        self.assertEqual(report['Confirmed heavy attacks'], 2)
        self.assertEqual(report['Completed rotations'], 1)
        self.assertEqual(self.hold.call_args_list.count(call(0.48)), 2)
        self.assertEqual(self.up.call_count, self.down.call_count)

    def test_heavy_uses_one_contact_until_prompt_clears_or_target_disappears(self):
        enemy = self.world.copy()
        enemy[35:61, 442:846] = screenshot('combat_boss.png')
        prompt = enemy.copy()
        crop = screenshot('combat_heavy.png')
        h, w = crop.shape[:2]
        prompt[489:489 + h, 941:941 + w] = crop
        lost = prompt.copy()
        lost[35:61, 442:846] = self.world[35:61, 442:846]
        self.task.engaged_at = 1
        self.task.next_frame.return_value = enemy
        for samples, extensions in (([prompt, prompt, enemy], 2), ([lost], 0), ([None], 0), ([prompt] * 20, 7)):
            with self.subTest(extensions=extensions):
                self.clock.side_effect = count(step=0.1)
                self.down.reset_mock()
                self.up.reset_mock()
                self.hold.reset_mock()
                self.capture.get_frame.side_effect = [self.feedback] + samples
                self.task.use_button(self.touch, ATTACK, 'hiyuki', heavy=True, before=prompt, deadline=90)
                self.down.assert_called_once()
                self.up.assert_called_once()
                self.assertEqual(self.hold.call_args_list, [call(0.04), call(0.48)] + [call(0.08)] * extensions)

    def test_charge_and_finisher_must_fit_remaining_time(self):
        self.clock.side_effect = None
        self.clock.return_value = 0
        with self.assertRaisesRegex(CombatStop, 'time limit'):
            self.task.use_button(self.touch, SKILL, 'lucilla', deadline=1)
        with self.assertRaisesRegex(CombatStop, 'time limit'):
            self.task.cast_liberation(self.touch, 'hiyuki', 0.5, finisher=True)
        self.down.assert_not_called()
        self.clock.side_effect = [0, 0.05, 0.6]
        with self.assertRaisesRegex(CombatStop, 'time limit'):
            self.task.use_button(self.touch, ATTACK, 'lucilla', heavy=True, deadline=1)
        self.down.assert_called_once()
        self.up.assert_called_once()
        self.assertNotIn('Confirmed combat inputs', self.task.info)

    def test_dodge_checks_icon_and_requires_a_new_contact(self):
        ready = screenshot('cloud_world.png')
        contact = ready.copy()
        cv2.circle(contact, DODGE, 46, (80, 230, 250), 3)
        replaced = ready.copy()
        replaced[580:681, 1082:1184] = 0
        self.task.next_frame.side_effect = [replaced, contact, ready, ready, ready]
        self.assertFalse(self.task.dodge(self.touch, 'hiyuki', 90))
        self.assertFalse(self.task.dodge(self.touch, 'hiyuki', 90))
        self.assertFalse(self.task.dodge(self.touch, 'suisui', 90))
        self.down.assert_not_called()
        self.capture.get_frame.return_value = ready
        with self.assertRaisesRegex(CombatInputUnconfirmed, 'Dodge unconfirmed'):
            self.task.dodge(self.touch, 'hiyuki', 90)
        self.down.assert_called_once()
        self.assertNotIn('Confirmed dodges', self.task.info)
        self.capture.get_frame.return_value = contact
        self.assertTrue(self.task.dodge(self.touch, 'hiyuki', 90))
        self.assertEqual(self.task.info['Confirmed dodges'], 1)
        self.assertEqual(self.task.info['Confirmed combat inputs'], 1)
        self.assertEqual(self.down.call_args_list, [call(42, 0, 1, *DODGE)] * 2)
        self.assertEqual(self.up.call_count, 2)

    def test_farm_does_not_use_single_encounter_evidence(self):
        farm = AndroidFarmCombatTask(self.executor, None)
        farm.sleep = Mock()
        farm.next_frame = Mock(return_value=self.suisui)
        farm.engaged_at = 1
        farm.boss_fight = True
        farm.drops = Mock(return_value={'Boss reward appeared'})
        with patch('src.task.AndroidAutoCombatTask.concerto') as concerto, \
                patch('src.task.AndroidAutoCombatTask.resonance') as resonance:
            farm.change_character(self.touch, 1, 'hiyuki', 'suisui', 90, False, before=self.world)
            farm.cast_liberation(self.touch, 'suisui', 90)
            self.assertFalse(farm.dodge(self.touch, 'suisui', 90))
        concerto.assert_not_called()
        resonance.assert_not_called()
        farm.drops.assert_not_called()
        self.assertEqual(farm.info['Confirmed switches'], 1)
        self.assertEqual(farm.info['Confirmed liberations'], 1)

    def test_previous_switches_do_not_verify_a_new_encounter(self):
        self.task.info_set('Confirmed switches', 3)
        self.task.reset_encounter()
        self.task.engaged_at = 1
        stunned = self.suisui.copy()
        stunned[600:675, 874:950] = 0
        self.assertFalse(self.task.switch_disabled(stunned, 'suisui'))
        self.task.next_frame.return_value = self.suisui
        self.task.change_character(self.touch, 1, 'hiyuki', 'suisui', 90, False)
        self.assertTrue(self.task.switch_disabled(stunned, 'suisui'))
        self.assertEqual(self.task.info['Confirmed switches'], 4)

    def test_farm_fight_uses_card_liberation_and_scene_specific_victory(self):
        boss = screenshot('combat_boss.png')
        reward = screenshot('combat_result.png')[380:470, :1000]
        second = AndroidTeam(('hiyuki', 'verina', 'suisui'), (1, 2, 3))
        teams = [(AndroidTeam(), self.world, self.suisui, 278),
                 (second, screenshot('combat_verina_upper.png'), screenshot('combat_verina_ready.png'), 186)]
        for team, start, active, row in teams:
            end = active.copy()
            start[35:61, 442:846] = boss
            active[35:61, 442:846] = boss
            end[380:470, :1000] = reward
            end[525:623, 780:878] = screenshot('combat_verina_spent.png')
            for task_class, outcome, liberation in ((AndroidFarmEchoTask, 'Victory', True),
                                                    (AndroidDomainTask, 'Disengaged', False)):
                farm = task_class(self.executor, None)
                farm.config = {'Use Liberation': liberation}
                farm.sleep = Mock()
                farm.next_frame = Mock(side_effect=[start] * 3 + [active] * 4 + [end] * 100)
                self.down.reset_mock()
                self.up.reset_mock()
                self.clock.side_effect = count(step=0.2)
                with self.subTest(task=task_class, team=team), farm.use_team(team), \
                        patch('src.task.AndroidAutoCombatTask.resonance') as resonance, \
                        self.assertRaises(CombatStop) as stop:
                    farm.fight(self.touch, False)
                self.assertEqual(stop.exception.outcome, outcome)
                resonance.assert_not_called()
                taps = [tap.args[3:] for tap in self.down.call_args_list]
                self.assertEqual(taps[0], (1173, row))
                self.assertEqual(taps.count(LIBERATION), int(liberation and team == second))
                self.assertEqual(self.up.call_count, len(taps))
                self.assertEqual(farm.info['Confirmed switches'], 1)

    def test_second_team_keeps_each_scene_deadline_and_feedback(self):
        second = AndroidTeam(('hiyuki', 'verina', 'suisui'), (1, 2, 3))
        start = screenshot('combat_verina_upper.png')
        active = screenshot('combat_verina_ready.png')
        for task_class, seconds, loss in ((AndroidAutoCombatTask, 90, 5), (AndroidFarmEchoTask, 120, 8),
                                          (AndroidDomainTask, 180, 8)):
            task = task_class(self.executor, None)
            task.config = {'Use Liberation': True}
            task.sleep = Mock()
            task.next_frame = Mock(return_value=active)
            task.drops = Mock(return_value={'Boss reward appeared'})
            task.log_info = Mock()
            with self.subTest(task=task_class), task.use_team(second), \
                    patch('src.task.AndroidAutoCombatTask.concerto', return_value=Energy.UNKNOWN) as concerto, \
                    patch('src.task.AndroidAutoCombatTask.resonance', return_value=Energy.NOT_READY) as resonance:
                self.assertEqual((task.combat_seconds, task.target_loss_seconds), (seconds, loss))
                task.engaged_at = 1
                task.boss_fight = True
                task.change_character(self.touch, 0, 'hiyuki', 'verina', seconds, False, before=start)
                spent = active.copy()
                spent[525:623, 780:878] = screenshot('combat_verina_spent.png')
                task.next_frame.return_value = spent
                if task_class is AndroidAutoCombatTask:
                    with self.assertRaisesRegex(CombatStop, 'Boss reward appeared'):
                        task.cast_liberation(self.touch, 'verina', seconds)
                    self.assertTrue(concerto.called and resonance.called)
                else:
                    task.cast_liberation(self.touch, 'verina', seconds)
                    concerto.assert_not_called()
                    resonance.assert_not_called()
                    task.drops.assert_not_called()
                    self.assertFalse(task.dodge(self.touch, 'verina', seconds))
                self.assertEqual(task.info['Confirmed switches'], 1)
                self.assertEqual(task.info['Confirmed liberations'], 1)
                self.assertFalse(self.touch.active)
