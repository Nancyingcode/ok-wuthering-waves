import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np
from ok import Box
from ok.feature.FeatureSet import FeatureSet
from onnxocr.onnx_paddleocr import ONNXPaddleOcr

from src.mumu import ANDROID_TASKS, android_config, daily_config
from src.task.AndroidAutoCombatTask import AndroidAutoCombatTask
from src.task.AndroidCombatTask import AndroidCombatTask
from src.task.AndroidDailyRoutineTask import AndroidDailyRoutineTask
from src.task.AndroidDailyTask import AndroidDailyClaimTask, AndroidDailyTask, CHESTS
from src.task.AndroidDomainTask import AndroidDomainTask
from src.task.AndroidFarmEchoTask import AndroidFarmEchoTask
from src.task.AndroidResidentCombatTask import AndroidResidentCombatTask
from src.task.AndroidRewardTask import AndroidMailTask, AndroidRadioTask
from src.task.AndroidTask import read_number

ROOT = Path(__file__).resolve().parents[1]


def screenshot(name):
    path = ROOT / 'ok_templates/android' / name
    if not path.exists():
        path = ROOT / 'tests/images/android' / name
    frame = cv2.imread(str(path))
    if frame is None:
        raise FileNotFoundError(path)
    return frame


class TestAndroidDaily(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = daily_config()
        cls.features = FeatureSet(False, None, 0.002, 0.002, **config['template_matching'])
        cls.ocr = ONNXPaddleOcr(use_angle_cls=False, **config['ocr']['params'])

    def setUp(self):
        self.task = self.make_task(AndroidDailyTask)

    def make_task(self, task_class):
        executor = SimpleNamespace(
            feature_set=self.features, device_manager=Mock(), scene=None, debug=False,
            config={'ocr': {'default': daily_config()['ocr']}, 'client': daily_config()['client']},
            ocr_lib=lambda _: self.ocr,
            blocked_by_pause=lambda: False, ocr_po_translation=None, text_fix={},
        )
        task = task_class(executor, None)
        task.click_box = Mock()
        task.next_frame = Mock()
        return task

    def test_android_task_registration_is_isolated(self):
        config = daily_config(tasks=ANDROID_TASKS)
        self.assertEqual(config['client'], 'cloud')
        self.assertNotIn('windows', config)
        self.assertFalse(config.get('trigger_tasks'))
        tasks = (AndroidDailyTask, AndroidDailyClaimTask, AndroidMailTask, AndroidRadioTask, AndroidCombatTask,
                 AndroidAutoCombatTask, AndroidFarmEchoTask, AndroidDomainTask, AndroidDailyRoutineTask)
        self.assertEqual(config['onetime_tasks'], [[cls.__module__, cls.__name__] for cls in tasks])
        self.assertEqual(len(daily_config()['onetime_tasks']), 1)
        self.assertFalse(daily_config().get('trigger_tasks'))
        self.assertFalse(daily_config(tasks=(AndroidDailyClaimTask,)).get('trigger_tasks'))
        self.assertEqual(android_config()['onetime_tasks'], config['onetime_tasks'])
        self.assertEqual(android_config()['trigger_tasks'],
                         [[AndroidResidentCombatTask.__module__, AndroidResidentCombatTask.__name__]])
        claim = self.make_task(AndroidDailyClaimTask)
        self.assertNotEqual(self.task.name, claim.name)
        self.assertTrue(claim.claim_rewards)
        self.assertFalse(self.task.claim_rewards)

    def test_domain_counters_and_row_are_separate_from_daily_progress(self):
        task = self.make_task(AndroidDomainTask)
        task.title = '玄幽东岳无音区'
        frame = screenshot('domain_tacet.png')
        self.assertEqual(task.balance(frame), (203, 50))
        self.assertEqual(task.direct_challenge(frame).y, 568)
        task.title = '贝币'
        self.assertIsNone(task.direct_challenge(frame))
        self.assertIsNone(task.balance(screenshot('daily.png')))
        frame[30:59, 670:776] = 0
        self.assertIsNone(task.balance(frame))

    def test_single_narrow_reserve_digit_in_guide_and_claim_dialog(self):
        task = self.make_task(AndroidDomainTask)
        task.once = 60
        guide = screenshot('domain_tacet.png')
        dialog = screenshot('domain_tacet_claim.png')
        # Reuse the leading digit of 127/240 for a reserve balance of one.
        for frame, offset in ((guide, 0), (dialog, 64)):
            frame[30:59, 670 + offset:776 + offset] = 0
            frame[30:59, 750 + offset:763 + offset] = dialog[30:59, 941:954]
        self.assertEqual(task.balance(guide), (203, 1))
        self.assertEqual(task.reward_dialog(dialog), (127, 1))

    def test_tacet_team_requires_full_title_and_all_members(self):
        task = self.make_task(AndroidDomainTask)
        frame = screenshot('domain_tacet_team.png')
        task.title = '影造圆庭·凝率'
        self.assertEqual(task.team_button(frame).name, '开启挑战')
        task.title = '影造圆庭'
        self.assertIsNone(task.team_button(frame))
        task.title = '影造圆庭·凝率'
        frame[531:586, 719:827] = 0
        self.assertIsNone(task.team_button(frame))

    def test_tacet_obscured_clock_needs_countdown(self):
        task = self.make_task(AndroidDomainTask)
        frame = screenshot('domain_tacet_clock.png')
        self.assertTrue(task.target_visible(frame, in_combat=True))
        frame[85:118, 603:710] = 0
        self.assertFalse(task.target_visible(frame, in_combat=True))

    def test_tacet_two_single_claims_restart_then_exit(self):
        task = self.make_task(AndroidDomainTask)
        task.once = 60
        task.info.update({'Waveplates used': 0, 'back_up_stamina': 0})
        task.begin_round = Mock()
        task.find_reward = Mock()
        task.verify_target = Mock()
        task.sleep = Mock()
        task.click = Mock()
        # Replay two separate live claims. One point regenerated between them.
        frames = []
        for name, copies in [('claim', 2), ('restart', 3), ('second', 2), ('exit', 3)]:
            frames.extend([screenshot(f'domain_tacet_{name}.png')] * copies)
        task.observe = Mock(side_effect=frames + [screenshot('combat_touch.png')] * 2)
        task.farm(Mock(), 127, 120, False)
        self.assertEqual(task.info['Waveplates used'], 120)
        self.assertEqual(task.info['Pending Waveplates'], 0)
        self.assertEqual(task.info['current_stamina'], 8)
        self.assertEqual([c.args[:2] for c in task.click.call_args_list], [(465, 452)] * 2)
        self.assertEqual([c.args[0].name for c in task.click_box.call_args_list], ['重新挑战', '退出副本'])

    def test_domain_price_and_settlement(self):
        task = self.make_task(AndroidDomainTask)
        self.assertTrue(task.target_visible(screenshot('domain_wave.png'), in_combat=True))
        task.once = 40
        frame = screenshot('domain_claim.png')
        self.assertEqual(task.reward_dialog(frame), (205, 50))
        task.once = 60
        self.assertIsNone(task.reward_dialog(frame))
        tacet = screenshot('domain_tacet_claim.png')
        self.assertEqual(task.reward_dialog(tacet), (127, 0))
        task.once = 40
        self.assertIsNone(task.reward_dialog(tacet))
        frame[431:474, 758:809] = 0
        self.assertIsNone(task.reward_dialog(frame))
        self.assertIsNone(task.reward_dialog(screenshot('reward.png')))
        self.assertEqual(task.settlement(screenshot('domain_result.png')), (125,))
        self.assertIsNone(task.settlement(frame))
        button = task.reward_prompt(screenshot('domain_prompt.png'))
        self.assertTrue(860 < button.x < 880 and 285 < button.y < 305)
        self.assertIsNone(task.reward_prompt(screenshot('domain_start.png')))
        task.click_box.assert_not_called()

    def test_domain_double_price_retries_only_an_empty_reading(self):
        task = self.make_task(AndroidDomainTask)
        labels = task.labels

        def read_labels(frame, area):
            if area == (756, 432, 50, 40):
                return primary
            return labels(frame, area)

        task.labels = read_labels
        primary = []
        for once, name, counters in ((40, 'domain_claim.png', (205, 50)), (60, 'domain_tacet_claim.png', (127, 0))):
            with self.subTest(once=once):
                task.once = once
                self.assertEqual(task.reward_dialog(screenshot(name)), counters)

        task.once = 40
        frame = screenshot('domain_claim.png')
        for texts in (('120',), ('8O',), ('080',), ('80', '120'), ('80', '8')):
            with self.subTest(texts=texts):
                primary = [Box(0, 0, 1, 1, name=text) for text in texts]
                self.assertIsNone(task.reward_dialog(frame))

    def test_wanji_absorption_receipt(self):
        task = self.make_task(AndroidFarmEchoTask)
        task.sleep = Mock()
        frame = screenshot('combat_touch.png')
        frame[330:426, 30:360] = screenshot('wanji_absorbed.png')
        task.next_frame.return_value = frame
        self.assertTrue(task.confirm_absorption())
        task.click_box.assert_not_called()

    def test_failed_restart_clears_previous_result(self):
        self.task.report = {'activity': 110}
        self.task.info['Daily activity'] = 110
        self.task.executor.device_manager.verify_target.side_effect = RuntimeError('package changed')
        with self.assertRaisesRegex(RuntimeError, 'package changed'):
            self.task.run()
        self.assertIsNone(self.task.report)
        self.assertEqual(self.task.info, {})
        self.task.click_box.assert_not_called()

    def test_navigation_screens(self):
        for name in ('world', 'terminal', 'daily', 'weekly', 'reward', 'mail', 'radio', 'radio_tasks'):
            with self.subTest(name=name):
                frame = screenshot(name + '.png')
                self.assertEqual(self.task.page(frame), name)
                self.assertIsNone(self.task.page(frame // 2))
        self.assertIsNone(self.task.page(np.zeros_like(frame)))
        with self.assertRaises(RuntimeError):
            self.task.page(frame[:, :1000])

    def test_disconnect_modal_blocks_input_even_though_button_matches(self):
        frame = screenshot('disconnected.png')
        self.assertIsNotNone(self.task.find_one('daily_claim', frame=frame))
        self.assertIsNone(self.task.page(frame))
        self.task.next_frame.return_value = frame
        with self.assertRaises(RuntimeError):
            self.task.return_to_world()
        self.task.click_box.assert_not_called()

    def test_real_zero_and_unearned_chests(self):
        frame = screenshot('daily.png')
        progress = self.task.progress(frame)
        self.assertEqual(progress, dict(activity=0, waveplates=0, task_claimable=True,
                                        chests={level: 'locked' for level in CHESTS}))
        frame[600:635, 243:332] = 0
        self.assertIsNone(self.task.activity(frame))

    def test_cloud_all_five_chests_ready_and_missing_marker(self):
        frame = screenshot('daily_all_ready.png')
        progress = self.task.progress(frame)
        self.assertEqual(progress['activity'], 140)
        self.assertEqual(progress['chests'], dict.fromkeys(CHESTS, 'ready'))
        frame[600:626, 683:709] = 0
        self.assertIsNone(self.task.ready_chest(frame, 40))

    def test_echo_counter_requires_its_own_task_title(self):
        task = self.make_task(AndroidDailyRoutineTask)
        self.assertEqual(task.echo_progress(screenshot('cloud_scrolled.png')), 1)
        self.assertIsNone(task.echo_progress(screenshot('daily.png')))

    def test_read_error_is_not_zero(self):
        for texts in ([], ['0/1'], ['180'], ['181/180'], ['1/180', '10/180']):
            boxes = [Box(0, 0, 1, 1, name=text) for text in texts]
            self.assertIsNone(read_number(boxes, r'([0-9]{1,3})/180', 180))

    def test_foreground_changed_before_navigation(self):
        manager = self.task.executor.device_manager
        manager.verify_target.side_effect = RuntimeError('package changed')
        with self.assertRaisesRegex(RuntimeError, 'package changed'):
            self.task.navigate('world', 'world_guide', 'daily')
        manager.verify_target.assert_called_once_with('com.kuro.cloudgame')
        self.task.click_box.assert_not_called()

    def test_native_client_is_explicit(self):
        self.task.executor.config.update(daily_config('native'))
        self.task.verify_target()
        self.task.executor.device_manager.verify_target.assert_called_once_with('com.kurogame.mingchao')

    def test_weekly_tab_must_switch_before_query(self):
        for offset in (0, 46):
            frame = screenshot('weekly.png')
            frame[75:114, 170 + offset:530 + offset] = frame[75:114, 170:530].copy()
            self.task.next_frame.return_value = frame
            with patch.object(self.task, 'wait_page', side_effect=['weekly', 'daily']):
                self.task.open_daily()
            tab = self.task.click_box.call_args.args[0]
            self.assertEqual(tab.name, 'daily_inactive')
            self.assertAlmostEqual(tab.x, 188 + offset, delta=1)

    def test_cloud_full_progress_and_scrolled_waveplates(self):
        world = screenshot('cloud_world.png')
        top = screenshot('cloud_daily.png')
        bottom = screenshot('cloud_scrolled.png')
        self.assertEqual(self.task.page(world), 'world')
        self.assertLess(self.task.scroll_thumb(top)[0], 5)
        self.assertGreater(self.task.scroll_thumb(bottom)[1], 434)
        self.task = self.make_task(AndroidDailyClaimTask)
        self.task.next_frame.side_effect = [top, top, bottom, bottom, world]
        self.task.swipe = Mock()
        self.task.executor.frame = bottom
        self.task.executor.wait_condition = lambda check, *args, **kwargs: check()
        with patch.object(self.task, 'wait_page', side_effect=['daily', 'world']):
            progress = self.task.run()
        self.assertEqual(progress['activity'], 110)
        self.assertEqual(progress['waveplates'], 180)
        self.assertEqual(progress['chests'], {level: 'claimed' for level in CHESTS})
        self.assertEqual(progress['collected'], [])
        self.assertEqual(self.task.info['Waveplates used'], '180/180')
        self.assertEqual(self.task.info['Chests collected this run'], '—')
        self.task.swipe.assert_called_once()
        self.task.click_box.assert_called_once()
        self.assertEqual(self.task.click_box.call_args.args[0].name, 'guide_close')

    def test_default_query_leaves_points_and_chest_untouched(self):
        for image in ('daily.png', 'earned.png'):
            with self.subTest(image=image):
                self.task.click_box.reset_mock()
                frame = screenshot(image)
                self.task.next_frame.side_effect = [frame, frame, screenshot('world.png')]
                with patch.object(self.task, 'wait_page', side_effect=['daily', 'world']):
                    progress = self.task.run()
                self.assertEqual(progress['collected'], [])
                self.task.click_box.assert_called_once()
                self.assertEqual(self.task.click_box.call_args.args[0].name, 'guide_close')

    def test_collect_points_and_chest_once_then_skip(self):
        daily = screenshot('daily.png')
        earned = screenshot('earned.png')
        claimed = screenshot('claimed.png')
        reward = screenshot('reward.png')
        self.task = self.make_task(AndroidDailyClaimTask)
        self.task.executor.frame = earned
        self.task.executor.wait_condition = lambda check, *args, **kwargs: check()
        self.task.next_frame.side_effect = [daily, daily, earned, earned, reward, claimed, claimed,
                                            screenshot('world.png')]
        with patch.object(self.task, 'wait_page', side_effect=['daily', 'reward', 'daily', 'world']):
            report = self.task.run()
        self.assertEqual(report['initial_activity'], 0)
        self.assertEqual(report['activity'], 20)
        self.assertEqual(report['collected'], [20])
        self.assertEqual(self.task.info['Daily activity'], '0 → 20')
        self.assertEqual(self.task.info['Chests collected this run'], [20])
        self.assertEqual([call.args[0].name for call in self.task.click_box.call_args_list],
                         ['daily_claim', 'chest_ready', 'reward_continue', 'guide_close'])
        self.task.click_box.reset_mock()
        self.task.collect(report)
        self.task.click_box.assert_not_called()

    def test_touch_claim_requires_a_second_verified_first_row(self):
        task = self.make_task(AndroidDailyClaimTask)
        frame = screenshot('daily.png')
        frame[138:218, 1020:1230] = screenshot('daily_touch_claim.png')
        before = task.progress(frame)
        self.assertIs(before['task_claimable'], True)
        scrolled = frame.copy()
        scrolled[:, 1244:1250] = screenshot('cloud_scrolled.png')[:, 1244:1250]
        wrong_page = screenshot('weekly.png')
        wrong_page[138:218, 1020:1250] = frame[138:218, 1020:1250]
        dimmed = frame.copy()
        dimmed[138:218, 1020:1230] //= 2
        for changed in (scrolled, wrong_page, dimmed, screenshot('disconnected.png'), screenshot('earned.png')):
            task.next_frame.return_value = changed
            with self.assertRaises(RuntimeError):
                task.claim_points(before)
            task.click_box.assert_not_called()
        task.next_frame.side_effect = [frame, screenshot('earned.png')]
        task.executor.frame = screenshot('earned.png')
        task.executor.wait_condition = lambda check, *args, **kwargs: check()
        self.assertEqual(task.claim_points(before)['activity'], 20)
        task.click_box.assert_called_once()
        self.assertEqual(task.click_box.call_args.args[0].name, 'daily_claim')

    def test_touch_claim_requires_unambiguous_text_and_enabled_color(self):
        frame = screenshot('daily.png')
        frame[138:218, 1020:1230] = screenshot('daily_touch_claim.png')
        for names in ([], ['前往'], ['已完成'], ['领取', '前往']):
            labels = [Box(0, 0, 1, 1, name=name) for name in names]
            with self.subTest(names=names), patch.object(self.task, 'ocr', return_value=labels):
                self.assertIsNone(self.task.claim_button(frame))
        button = frame[138:218, 1020:1230]
        button[:] = cv2.cvtColor(button, cv2.COLOR_BGR2GRAY)[:, :, None]
        self.assertIsNone(self.task.claim_button(frame))

    def test_unknown_first_row_stops_before_ready_chest_but_query_remains_read_only(self):
        frame = screenshot('earned.png')
        frame[232:312, 1020:1230] = screenshot('daily_touch_claim.png')
        frame[138:218, 1020:1230] = screenshot('cloud_scrolled.png')[195:275, 1020:1230]
        self.task.next_frame.side_effect = [frame, frame, screenshot('world.png')]
        with patch.object(self.task, 'wait_page', side_effect=['daily', 'world']):
            progress = self.task.run()
        self.assertIsNone(progress['task_claimable'])
        self.assertEqual(progress['chests'][20], 'ready')
        self.assertEqual([c.args[0].name for c in self.task.click_box.call_args_list], ['guide_close'])
        task = self.make_task(AndroidDailyClaimTask)
        task.next_frame.return_value = frame
        with patch.object(task, 'wait_page', return_value='daily'), self.assertRaisesRegex(RuntimeError, 'first daily'):
            task.run()
        task.click_box.assert_not_called()

    def test_unknown_row_after_points_stops_before_chest(self):
        task = self.make_task(AndroidDailyClaimTask)
        after = task.progress(screenshot('earned.png'))
        after['task_claimable'] = None
        with patch.object(task, 'claim_points', return_value=after) as claim:
            with self.assertRaisesRegex(RuntimeError, 'first daily'):
                task.collect(task.progress(screenshot('daily.png')))
        claim.assert_called_once()
        task.click_box.assert_not_called()

    def test_missing_or_contradictory_progress_blocks_rewards(self):
        progress = self.task.progress(screenshot('earned.png'))
        for points in (None, 0, 100):
            self.task.collect(dict(progress, activity=points))
        self.task.collect(dict(progress, chests={**progress['chests'], 20: 'unknown'}))
        self.task.click_box.assert_not_called()

    def test_ambiguous_point_settlement_never_retries(self):
        frame = screenshot('daily.png')
        self.task.next_frame.return_value = frame
        self.task.executor.wait_condition = Mock(return_value=None)
        with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
            self.task.collect(self.task.progress(frame))
        self.task.click_box.assert_called_once()

    def test_unconfirmed_chest_stops_after_one_tap(self):
        earned = screenshot('earned.png')
        self.task.next_frame.side_effect = [earned, screenshot('reward.png'), earned]
        with patch.object(self.task, 'wait_page', side_effect=['reward', 'daily']):
            with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
                self.task.collect(self.task.progress(earned))
        self.assertEqual([call.args[0].name for call in self.task.click_box.call_args_list],
                         ['chest_ready', 'reward_continue'])

    def test_daily_scrollbar_after_leaving_controller_mode(self):
        for name in ('cloud_daily.png', 'cloud_scrolled.png'):
            frame = screenshot(name)
            expected = self.task.scroll_thumb(frame)
            self.assertIsNotNone(expected)
            shifted = np.roll(frame, -2, axis=1)
            self.assertEqual(self.task.scroll_thumb(shifted), expected)

    def test_covered_scrollbar_prevents_blind_swipes(self):
        frame = screenshot('cloud_daily.png')
        frame[:, 1246:1250] = 0
        self.task.next_frame.return_value = frame
        self.task.swipe = Mock()
        with self.assertRaisesRegex(RuntimeError, 'top'):
            self.task.first_page()
        self.task.swipe.assert_not_called()

    def test_no_waveplate_value_after_stalled_scroll(self):
        self.task.next_frame.return_value = screenshot('cloud_daily.png')
        self.task.executor.wait_condition = Mock(return_value=None)
        self.task.swipe = Mock()
        self.assertIsNone(self.task.find_waveplates())
        self.task.swipe.assert_called_once()

    def test_terminal_fallback_and_return(self):
        world = screenshot('world.png')
        world[25:65, 915:953] = 0
        terminal = screenshot('terminal.png')
        self.task.next_frame.side_effect = [world, world, terminal, screenshot('daily.png'), terminal, world]
        with patch.object(self.task, 'wait_page', side_effect=['world', 'terminal', 'daily', 'terminal', 'world']):
            self.task.open_daily()
            self.task.return_to_world()
        self.assertEqual([call.args[0].name for call in self.task.click_box.call_args_list],
                         ['world_terminal', 'terminal_guide', 'guide_close', 'terminal_close'])

    def test_mail_collect_all_and_skip_afterwards(self):
        task = self.make_task(AndroidMailTask)
        terminal = screenshot('terminal.png')
        world = screenshot('cloud_world.png')
        done = screenshot('mail_done.png')
        task.next_frame.side_effect = [world, terminal, screenshot('mail.png'), screenshot('reward.png'),
                                       done, done, terminal, world]
        pages = ['world', 'terminal', 'mail', 'reward', 'mail', 'terminal', 'world']
        with patch.object(task, 'wait_page', side_effect=pages):
            self.assertEqual(task.run(), {'mail': True})
        self.assertEqual([call.args[0].name for call in task.click_box.call_args_list],
                         ['world_terminal', 'terminal_mail', 'mail_collect', 'reward_continue',
                          'menu_close', 'terminal_close'])
        task.click_box.reset_mock()
        task.next_frame.side_effect = [done, done, world]
        with patch.object(task, 'wait_page', side_effect=['mail', 'world']):
            self.assertEqual(task.run(), {'mail': False})
        task.click_box.assert_called_once()
        self.assertEqual(task.click_box.call_args.args[0].name, 'menu_close')

    def test_mail_cannot_substitute_delete_or_retry(self):
        task = self.make_task(AndroidMailTask)
        mail = screenshot('mail.png')
        task.next_frame.side_effect = [mail, screenshot('reward.png'), mail]
        with patch.object(task, 'wait_page', side_effect=['reward', 'mail']):
            with self.assertRaisesRegex(RuntimeError, 'without retry'):
                task.collect_mail()
        self.assertEqual([call.args[0].name for call in task.click_box.call_args_list],
                         ['mail_collect', 'reward_continue'])
        task.click_box.reset_mock()
        mail[640:680, 65:286] = mail[640:680, 313:534]
        task.next_frame.side_effect = [mail]
        with self.assertRaisesRegex(RuntimeError, 'Collect All'):
            task.collect_mail()
        task.click_box.assert_not_called()

    def test_controller_mail_and_world(self):
        task = self.make_task(AndroidMailTask)
        world = screenshot('world_pad.png')
        mail = screenshot('mail_pad.png')
        self.assertEqual(task.page(mail), 'mail')
        self.assertIsNone(task.mail_button(mail))
        mail[250:300, 90:150] = screenshot('mail.png')[250:300, 90:150]
        self.assertEqual(task.mail_button(mail).name, 'mail_collect')
        self.assertEqual(task.page(world), 'world')
        task.next_frame.return_value = world
        with patch.object(task, 'wait_page', return_value='terminal'):
            task.open_terminal()
        self.assertEqual(task.click_box.call_args.args[0].name, 'world_pad_menu')

    def test_controller_world_with_character_action_instead_of_sprint(self):
        frame = screenshot('pad_hints.png')
        self.assertIsNone(self.task.page(frame))
        frame[20:55, 1200:1240] = screenshot('world_pad.png')[20:55, 1200:1240]
        self.assertEqual(self.task.page(frame), 'world')
        self.assertIsNone(self.task.page(frame // 2))
        frame[630:665, 1200:1240] = 0
        self.assertIsNone(self.task.page(frame))

    def test_terminal_with_controller_focus_on_guide(self):
        terminal = screenshot('terminal_pad.png')
        self.assertEqual(self.task.page(terminal), 'terminal')
        self.assertIsNone(self.task.page(terminal // 2))
        self.task.next_frame.return_value = terminal
        with patch.object(self.task, 'wait_page', side_effect=['terminal', 'daily']):
            self.task.open_daily()
        self.assertEqual(self.task.click_box.call_args.args[0].name, 'terminal_pad_guide')

    def test_podcast_exp_rollover_then_level_rewards(self):
        task = self.make_task(AndroidRadioTask)
        ready = screenshot('radio_ready.png')
        upgraded = screenshot('echo_claim.png')
        levels = screenshot('lv_ready.png')
        done = screenshot('lv_done.png')
        self.assertEqual(task.progress(ready), (47, 900))
        self.assertEqual(task.progress(upgraded), (48, 600))
        task.executor.frame = upgraded
        task.executor.wait_condition = lambda check, *args, **kwargs: check()
        task.next_frame.side_effect = [ready, ready, upgraded, upgraded, levels, levels,
                                       screenshot('reward_pad.png'), done, done, screenshot('world_pad.png')]
        with patch.object(task, 'wait_page', side_effect=['radio_tasks', 'radio', 'reward', 'radio', 'world']):
            self.assertEqual(task.run(), {'exp': True, 'levels': True})
        self.assertEqual([call.args[0].name for call in task.click_box.call_args_list],
                         ['radio_collect', 'radio_rewards_tab', 'radio_collect', 'reward_pad_back', 'menu_close'])

    def test_podcast_nothing_to_claim_skips_both_purchases(self):
        task = self.make_task(AndroidRadioTask)
        radio = screenshot('radio.png')
        tasks = screenshot('radio_tasks.png')
        task.next_frame.side_effect = [radio, tasks, tasks, radio, radio, screenshot('world.png')]
        with patch.object(task, 'wait_page', side_effect=['radio', 'radio_tasks', 'radio', 'world']):
            self.assertEqual(task.run(), {'exp': False, 'levels': False})
        self.assertEqual([call.args[0].name for call in task.click_box.call_args_list],
                         ['radio_tasks_tab', 'radio_rewards_tab', 'menu_close'])

    def test_podcast_inconsistent_markers_or_overlay_block_claim(self):
        task = self.make_task(AndroidRadioTask)
        for y1, y2, x1, x2 in [(620, 680, 750, 995), (100, 140, 68, 94), (112, 188, 130, 480)]:
            frame = screenshot('lv_ready.png')
            frame[y1:y2, x1:x2] = 0
            task.next_frame.return_value = frame
            with self.assertRaises(RuntimeError):
                task.tap_collect('radio')
        ready = screenshot('radio_ready.png')
        task.next_frame.side_effect = [ready, ready // 2]
        with self.assertRaisesRegex(RuntimeError, 'blocked'):
            task.collect_exp()
        task.click_box.assert_not_called()

    def test_podcast_no_exp_increase_stops_after_one_click(self):
        task = self.make_task(AndroidRadioTask)
        task.next_frame.return_value = screenshot('radio_ready.png')
        task.executor.frame = task.next_frame.return_value
        task.executor.wait_condition = lambda check, *args, **kwargs: check()
        with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
            task.collect_exp()
        task.click_box.assert_called_once()
