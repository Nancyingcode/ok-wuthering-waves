"""Trusted, synchronous role scripts. All actions are checked by the encounter task."""


class BaseChar:
    PACKAGE_ID = None

    def __init__(self, name, team, state, request):
        self.name = name
        self.team = team
        self.state = state
        self._request = request

    def do_perform(self):
        raise NotImplementedError

    def click_resonance(self):
        return self._request(self, 'skill')

    def click_echo(self):
        return self._request(self, 'echo')

    def click_liberation(self, phase='any'):
        return self._request(self, 'liberation', phase)

    def normal_attack(self, count=1, heavy_on_prompt=False):
        for index in range(count):
            self._request(self, 'attack', (index, heavy_on_prompt))

    def heavy_attack(self):
        return self._request(self, 'heavy')

    def dodge(self):
        return self._request(self, 'dodge')

    def is_con_full(self):
        return self._request(self, 'concerto')

    def resonance_energy(self):
        return self._request(self, 'energy')

    def intro_available(self, target):
        return self._request(self, 'intro', target)

    def skill_ready(self):
        return self._request(self, 'skill_ready')

    def transformed(self):
        return self._request(self, 'form')

    def switch_next_char(self, target=None):
        """Request the next turn. Only a confirmed switch starts its do_perform."""
        self._request(self, 'switch', target)

    def on_combat_end(self):
        pass
