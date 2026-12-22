from pathlib import Path
from unittest.mock import patch

from config import config
from ok.test.TaskTestCase import TaskTestCase
from src.Labels import Labels
from src.char.BaseChar import CharType, Elements
from src.char.CharFactory import apply_team_char_classes, get_char_by_pos
from src.char.Hiyuki import Hiyuki
from src.char.Sanhua import Sanhua
from src.char.Verina import Verina
from src.task.AutoCombatTask import AutoCombatTask


ROOT = Path(__file__).resolve().parents[1]


class TestHiyukiSkin(TaskTestCase):
    task_class = AutoCombatTask
    config = {**config, 'template_matching': dict(config['template_matching'])}

    def test_both_portraits_resolve_to_canonical_hiyuki(self):
        for image in ('hiyuki1.png', 'hiyuki3.png', 'hiyuki-skin.png', 'hiyuki-skin-inactive.png'):
            with self.subTest(image=image):
                self.set_image(str(ROOT / 'ok_templates' / image))
                char = get_char_by_pos(self.task, self.task.get_box_by_name('box_char_1'), 0, None)
                self.assertIsInstance(char, Hiyuki)
                self.assertEqual(char.char_name, Labels.char_hiyuki)
                self.assertEqual(char.char_type, CharType.MAIN_DPS)
                self.assertEqual(char.ring_index, Elements.ICE)

    def test_cached_hiyuki_recognizes_new_skin(self):
        self.set_image(str(ROOT / 'ok_templates/hiyuki-skin.png'))
        old = Hiyuki(self.task, 0, char_name=Labels.char_hiyuki, confidence=0.99,
                     ring_index=Elements.ICE)
        char = get_char_by_pos(self.task, self.task.get_box_by_name('box_char_1'), 0, old)
        self.assertIs(char, old)
        self.assertEqual(char.char_name, Labels.char_hiyuki)
        self.assertEqual(char.ring_index, Elements.ICE)
        self.assertEqual(char.char_type, CharType.MAIN_DPS)

    def test_alternate_skin_keeps_custom_team_and_cached_state(self):
        class TeamHiyuki(Hiyuki):
            pass

        self.set_image(str(ROOT / 'ok_templates/hiyuki-skin.png'))
        box = self.task.get_box_by_name('box_char_1')
        hiyuki = get_char_by_pos(self.task, box, 0, None)
        hiyuki.confidence = 0.99
        hiyuki.lib2_count = 2
        chars = [hiyuki, Sanhua(self.task, 1, char_name=Labels.char_sanhua),
                 Verina(self.task, 2, char_name=Labels.char_verina)]
        with patch('src.char.CharFactory.load_team_char_class', side_effect=[TeamHiyuki, Sanhua, Verina]) as load:
            team_char = apply_team_char_classes(self.task, chars)[0]

        load.assert_any_call(Hiyuki, ('Hiyuki', 'Sanhua', 'Verina'))
        self.assertIsInstance(team_char, TeamHiyuki)
        self.assertEqual(team_char.char_name, Labels.char_hiyuki)
        self.assertEqual(team_char.lib2_count, 2)
        self.assertIs(get_char_by_pos(self.task, box, 0, team_char), team_char)

    def test_new_portrait_does_not_match_other_occupied_slots(self):
        for image in ('hiyuki-skin.png', 'hiyuki-skin-inactive.png'):
            self.set_image(str(ROOT / 'ok_templates' / image))
            for slot in (2, 3):
                with self.subTest(image=image, slot=slot):
                    self.assertIsNone(self.task.find_one(
                        Labels.char_hiyuki2, box=self.task.get_box_by_name(f'box_char_{slot}'), threshold=0.6))
