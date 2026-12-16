from src.combat.android_char.BaseChar import BaseChar


class Hiyuki(BaseChar):
    def do_perform(self):
        self.click_resonance()
        self.click_echo()
        self.click_liberation(phase='first')
        self.normal_attack(6, heavy_on_prompt=True)
        self.click_liberation()
        self.switch_next_char()
