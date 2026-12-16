from src.combat.android_char.BaseChar import BaseChar


class Lucilla(BaseChar):
    def do_perform(self):
        self.click_resonance()
        self.click_echo()
        self.click_liberation()
        self.normal_attack(2)
        self.switch_next_char()
