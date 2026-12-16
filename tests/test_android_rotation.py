from itertools import count
from unittest.mock import Mock, call, patch

from src.combat.AndroidRotation import ATTACK, ECHO, LIBERATION, SKILL
from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidAutoCombatTask import AndroidAutoCombatTask, AndroidFarmCombatTask
from tests.test_android_combat import AndroidCombatCase
from tests.test_android_daily import screenshot


class TestAndroidRotation(AndroidCombatCase):
    task_class = AndroidAutoCombatTask

    def setUp(self):
        super().setUp()
        lucilla = screenshot('combat_switched.png')
        suisui = self.world.copy()
        suisui[248:310, 1140:1210] = lucilla[156:218, 1140:1210]
        # The original practice sample has both Hiyuki buttons cooling down.
        hiyuki = self.world.copy()
        hiyuki[400:690, 765:1250] = screenshot('combat_buttons.png')
        self.capture.get_frame.return_value = hiyuki
        self.frames = [hiyuki, suisui, lucilla]

    @staticmethod
    def overlay(frame, name, x, y):
        result = frame.copy()
        crop = screenshot(f'combat_{name}.png')
        h, w = crop.shape[:2]
        result[y:y + h, x:x + w] = crop
        return result

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def replay_rotation(self, start, hold, *, transformed=False):
        self.down.reset_mock()
        self.up.reset_mock()
        self.task.config = {'Practice one rotation': True}
        frames = iter(self.frames[start + 1:] + self.frames[:start + 1])
        self.task.next_frame.return_value = self.frames[start]
        if transformed:
            self.task.next_frame.return_value = self.overlay(self.frames[start], 'transformed', 985, 525)

        def tap(handle, display, finger, x, y):
            if x == 1173:
                self.task.next_frame.return_value = next(frames)
            elif transformed and self.down.call_count == 2:
                self.task.next_frame.return_value = self.frames[start]
            return 0

        self.down.side_effect = tap
        with patch('src.task.AndroidAutoCombatTask.monotonic', side_effect=count(step=0.1)):
            report = self.task.run()
        self.assertEqual(report['Combat result'], 'Practice complete')
        self.assertEqual(report['Completed rotations'], 1)
        self.assertEqual(report['Confirmed switches'], 3)
        self.assertEqual(report['Confirmed liberations'], 0)
        self.assertEqual(report['Confirmed combat inputs'], 16 if transformed else 14)
        self.assertEqual(self.up.call_args_list, [call(42, 0, 1)] * self.down.call_count)
        self.assertEqual(hold.call_args_list.count(call(1.25)), 1)
        self.assertEqual(hold.call_args_list.count(call(0.48)), 2 if transformed else 0)
        return [tap.args[3:] for tap in self.down.call_args_list]

    def test_default_practice_from_each_start(self):
        suisui = [(1173, 278), SKILL, ECHO, ATTACK, ATTACK]
        lucilla = [(1173, 186), SKILL, ECHO, ATTACK, ATTACK]
        hiyuki = [(1173, 186)] + [ATTACK] * 6
        for start, expected in enumerate((suisui + lucilla + hiyuki, lucilla + hiyuki + suisui,
                                          hiyuki + suisui + lucilla)):
            with self.subTest(start=start):
                self.assertEqual(self.replay_rotation(start), expected)

    def test_farm_lucilla_finishes_transformation_before_first_switch(self):
        self.task = AndroidFarmCombatTask(self.executor, None)
        self.task.sleep = Mock()
        self.task.next_frame = Mock()
        taps = self.replay_rotation(2, transformed=True)
        self.assertEqual(taps[:3], [ATTACK, ATTACK, (1173, 186)])

    @patch.object(MuMuTouch, 'hold', return_value=None)
    def test_hiyuki_reserves_finisher_until_after_enhanced_chain(self, hold):
        self.task.config = {}
        hiyuki, _, lucilla = self.frames
        self.task.next_frame.return_value = self.overlay(lucilla, 'boss', 442, 35)
        enemy = self.overlay(hiyuki, 'boss', 442, 35)
        finisher = self.overlay(enemy, 'finisher', 780, 525)
        prompt = self.overlay(finisher, 'heavy', 941, 489)

        def tap(handle, display, finger, x, y):
            if x == 1173:
                self.task.next_frame.return_value = prompt
            elif (x, y) == ATTACK:
                self.task.next_frame.return_value = finisher
            elif (x, y) == LIBERATION:
                self.task.next_frame.return_value = hiyuki
            return 0

        self.down.side_effect = tap
        with patch('src.task.AndroidAutoCombatTask.monotonic', side_effect=count(step=0.1)):
            report = self.task.run()
        self.assertEqual(report['Combat result'], 'Disengaged')
        self.assertEqual(report['Confirmed liberations'], 1)
        self.assertEqual(report['Confirmed combat inputs'], 7)
        self.assertEqual(report['Completed rotations'], 0)
        taps = [press.args[3:] for press in self.down.call_args_list]
        self.assertEqual(taps, [(1173, 186)] + [ATTACK] * 6 + [LIBERATION])
        self.assertEqual(hold.call_args_list.count(call(0.48)), 1)
        self.assertEqual(hold.call_args_list[-1], call(0.75))
        self.assertEqual(self.up.call_count, self.down.call_count)
