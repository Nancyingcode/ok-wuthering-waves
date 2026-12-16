from src.combat.android_char.Lucilla import Lucilla as BuiltinLucilla


class Lucilla(BuiltinLucilla):
    PACKAGE_ID = 'Hiyuki_Lucilla_Suisui-1.0.0'

    def do_perform(self):
        super().do_perform()
