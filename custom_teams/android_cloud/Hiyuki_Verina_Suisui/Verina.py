from src.combat.android_char.Verina import Verina as BuiltinVerina


class Verina(BuiltinVerina):
    PACKAGE_ID = 'Hiyuki_Verina_Suisui-1.0.0'

    def do_perform(self):
        if self.state.get('prepared'):
            return super().do_perform()
        self.click_resonance()
        self.click_echo()
        self.click_liberation()
        self.switch_next_char('suisui')
