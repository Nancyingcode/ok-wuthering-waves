from src.combat.android_char.Hiyuki import Hiyuki as BuiltinHiyuki


class Hiyuki(BuiltinHiyuki):
    PACKAGE_ID = 'Hiyuki_Lucilla_Suisui-1.0.0'

    def do_perform(self):
        super().do_perform()
