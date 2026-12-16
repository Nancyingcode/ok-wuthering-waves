"""Per-instance team settings for a single Android encounter."""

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


def configured_rotation(settings):
    if any(key in settings for key in TEAM_SLOTS):
        team = tuple(settings.get(key) for key in TEAM_SLOTS)
    else:
        team = DEFAULT_TEAM
    supported = all(isinstance(member, str) and member in STRATEGIES for member in team)
    if not supported or len(set(team)) != 3:
        raise ValueError('Select three different supported characters in team slots 1–3.')
    order = settings.get(ORDER_KEY, DEFAULT_ORDER_LABEL)
    if not isinstance(order, str) or order not in ORDERS:
        raise ValueError('Select a rotation order that uses each team slot once.')
    return tuple(team[slot - 1] for slot in ORDERS[order])
