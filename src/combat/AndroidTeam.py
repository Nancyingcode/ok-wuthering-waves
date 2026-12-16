"""Per-instance settings and immutable Android combat teams."""

from dataclasses import dataclass

from ok import Config

from src.combat.AndroidRotation import DEFAULT_ORDER, DEFAULT_TEAM, STRATEGIES

TEAM_SLOTS = ('Team slot 1', 'Team slot 2', 'Team slot 3')
ORDER_KEY = 'Rotation order'
DEFAULT_ORDER_LABEL = ' → '.join(map(str, DEFAULT_ORDER))
# The active character fixes the starting point, leaving only two directions.
ORDERS = {DEFAULT_ORDER_LABEL: DEFAULT_ORDER, '1 → 2 → 3': (1, 2, 3)}


class AndroidTeamConfig(Config):
    def verify_config(self, current, default_config):
        # Config normally replaces missing or mistyped JSON values with defaults.
        # Only legacy teams qualify for that migration. Leave broken selections
        # blank so a later launch cannot silently run a different team.
        invalid = {}
        if any(key in current for key in TEAM_SLOTS):
            invalid = {key: '' for key in TEAM_SLOTS if not isinstance(current.get(key), str)}
        if ORDER_KEY in current and not isinstance(current[ORDER_KEY], str):
            invalid[ORDER_KEY] = ''
        modified = super().verify_config({**current, **invalid}, default_config)
        return modified or bool(invalid)


@dataclass(frozen=True)
class AndroidTeam:
    slots: tuple[str, str, str] = DEFAULT_TEAM
    order: tuple[int, int, int] = DEFAULT_ORDER

    def __post_init__(self):
        supported = isinstance(self.slots, tuple) and all(
            isinstance(member, str) and member in STRATEGIES for member in self.slots)
        if not supported or len(self.slots) != 3 or len(set(self.slots)) != 3:
            raise ValueError('Select three different supported characters in team slots 1–3.')
        if self.order not in ORDERS.values() or any(type(slot) is not int for slot in self.order):
            raise ValueError('Select a rotation order that uses each team slot once.')

    @property
    def rotation(self):
        return tuple(self.slots[slot - 1] for slot in self.order)


DEFAULT_LINEUP = AndroidTeam()
FARM_TEAMS = (DEFAULT_LINEUP, AndroidTeam(('hiyuki', 'verina', 'suisui'), (1, 2, 3)))


def configured_team(settings):
    if any(key in settings for key in TEAM_SLOTS):
        team = tuple(settings.get(key) for key in TEAM_SLOTS)
    else:
        team = DEFAULT_TEAM
    order = settings.get(ORDER_KEY, DEFAULT_ORDER_LABEL)
    if not isinstance(order, str) or order not in ORDERS:
        raise ValueError('Select a rotation order that uses each team slot once.')
    return AndroidTeam(team, ORDERS[order])


def configured_rotation(settings):
    return configured_team(settings).rotation


def farm_team(settings, *, team=None):
    # Daily runs supply only the team. Liberation and other controls still
    # belong to each standalone card, even if its team selection is invalid.
    selected = configured_team(settings) if team is None else team
    if not isinstance(selected, AndroidTeam) or selected not in FARM_TEAMS:
        raise ValueError('Unsupported farming team or rotation order.')
    return selected


def add_team_settings(task):
    task.config_class = AndroidTeamConfig
    for key, member in zip(TEAM_SLOTS, DEFAULT_TEAM):
        task.default_config[key] = member
        task.config_type[key] = {'type': 'drop_down', 'options': list(STRATEGIES)}
    task.default_config[ORDER_KEY] = DEFAULT_ORDER_LABEL
    task.config_type[ORDER_KEY] = {'type': 'drop_down', 'options': list(ORDERS)}
    task.config_description[ORDER_KEY] = 'Switch to the next slot after the active character.'
