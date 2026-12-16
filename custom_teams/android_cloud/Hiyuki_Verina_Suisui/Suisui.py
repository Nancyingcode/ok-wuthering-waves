from src.combat.android_char.Suisui import Suisui as BuiltinSuisui


class Suisui(BuiltinSuisui):
    PACKAGE_ID = 'Hiyuki_Verina_Suisui-1.0.0'

    def do_perform(self):
        self.state['prepared'] = True
        super().do_perform()
