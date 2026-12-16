import unittest

import numpy as np

from src.combat.AndroidEnergy import DODGE, Energy, concerto, intro_prompt, resonance
from src.combat.AndroidRotation import liberation_ready
from src.task.AndroidCombatTask import pressed
from tests.test_android_daily import screenshot


def energy_frame(name, world=None):
    # All four regions in a strip come from the same capture. Preserve
    # relative timing without storing the player's UID or the whole scene.
    strip = screenshot(f'combat_energy_{name}.png')
    frame = np.zeros((720, 1280, 3), np.uint8) if world is None else world.copy()
    frame[598:696, 448:546] = strip[:, :98]
    frame[525:623, 780:878] = strip[:, 98:196]
    if strip.shape[1] > 196:
        frame[135:233, 1104:1224] = strip[:, 196:316]
        frame[227:325, 1104:1224] = strip[:, 316:]
    return frame


class TestAndroidEnergy(unittest.TestCase):
    def test_both_intro_outlines_clear_after_switch(self):
        for team in ('lucilla', 'verina'):
            with self.subTest(team=team):
                before = energy_frame(team + '_before')
                after = energy_frame(team + '_after')
                self.assertIs(concerto(before), Energy.READY)
                self.assertIs(concerto(after), Energy.NOT_READY)
                for slot in (0, 1):
                    self.assertIs(intro_prompt(before, slot), Energy.READY)
                    self.assertIs(intro_prompt(after, slot), Energy.NOT_READY)
                    shifted = np.roll(before, 19, axis=1)
                    self.assertIs(intro_prompt(shifted, slot), Energy.READY)

    def test_energy_sources_are_independent(self):
        gold = energy_frame('gold')
        self.assertIs(concerto(gold), Energy.NOT_READY)
        self.assertIs(resonance(gold), Energy.READY)
        before = energy_frame('lucilla_before')
        self.assertIs(concerto(before), Energy.READY)
        self.assertFalse(liberation_ready(before))
        self.assertIs(resonance(energy_frame('verina_after')), Energy.NOT_READY)
        self.assertIs(resonance(energy_frame('lucilla_after')), Energy.NOT_READY)
        self.assertIs(resonance(screenshot('combat_verina_ready.png')), Energy.READY)
        self.assertIs(resonance(energy_frame('glare')), Energy.UNKNOWN)

    def test_near_full_concerto_with_a_continuous_gap_is_not_ready(self):
        frame = energy_frame('verina_before')
        self.assertIs(concerto(frame), Energy.READY)
        frame[656:661, 511:518] = 90
        self.assertIs(concerto(frame), Energy.UNKNOWN)
        self.assertIs(intro_prompt(frame, 0), Energy.READY)

    def test_hidden_hud_is_not_evidence_of_spent_energy(self):
        for level in (0, 125, 255):
            frame = np.full((720, 1280, 3), level, np.uint8)
            self.assertIs(concerto(frame), Energy.UNKNOWN)
            self.assertIs(resonance(frame), Energy.UNKNOWN)
            self.assertIs(intro_prompt(frame, 1), Energy.UNKNOWN)
        frame = energy_frame('verina_before')
        frame[135:230, 1104:1224] = 0
        self.assertIs(intro_prompt(frame, 0), Energy.UNKNOWN)
        self.assertIs(intro_prompt(frame, 1), Energy.READY)

    def test_first_cast_and_both_finisher_colours(self):
        for name in ('liberation', 'blue_finisher', 'finisher'):
            with self.subTest(name=name):
                frame = energy_frame('verina_after')
                crop = screenshot(f'combat_{name}.png')
                frame[525:525 + crop.shape[0], 780:780 + crop.shape[1]] = crop
                self.assertIs(resonance(frame), Energy.READY)

    def test_dodge_contact_on_device(self):
        frame = screenshot('cloud_world.png')
        self.assertFalse(pressed(frame, DODGE, 46))
        frame[580:681, 1082:1184] = screenshot('combat_dodge_pressed.png')
        self.assertTrue(pressed(frame, DODGE, 46))
