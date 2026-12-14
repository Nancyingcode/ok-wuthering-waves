"""One encounter or one practice rotation on the cloud touch HUD."""

from time import monotonic

from ok import Box, find_color_rectangles

from src.combat.MuMuTouch import MuMuTouch
from src.task.AndroidCombatTask import AndroidCombatBase, SKILL, TEAM_Y, pressed, skill_cooldown

ATTACK = (1025, 566)
ECHO = (912, 513)
NEXT_MEMBER = {'hiyuki': 'suisui', 'suisui': 'lucilla', 'lucilla': 'hiyuki'}
NORMAL_ATTACKS = {'suisui': 2, 'lucilla': 2, 'hiyuki': 6}
ENEMY_RED = {'r': (165, 240), 'g': (45, 99), 'b': (40, 92)}
BOSS_ORANGE = {'r': (230, 255), 'g': (25, 190), 'b': (0, 90)}


def enemy_visible(frame):
    # Exclude the minimap, notification dots, party and ability effects on the HUD.
    bars = find_color_rectangles(frame, ENEMY_RED, 32, 3, max_height=8, max_width=180,
                                 threshold=0.9, box=Box(205, 92, 895, 385))
    if bars:
        return True
    return bool(find_color_rectangles(frame, BOSS_ORANGE, 48, 4, max_height=10, threshold=0.9,
                                      box=Box(380, 32, 520, 58)))


class AndroidAutoCombatTask(AndroidCombatBase):
    # Landing and switching can briefly obscure the jump icon or portraits.
    layout_attempts = 5

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = 'Fixed team auto combat'
        self.description = ('Hiyuki, Lucilla and Suisui. Use IPC and touch controls. '
                            'Wait for an enemy health bar and fight one encounter.')
        self.default_config = {'Practice one rotation': False}
        self.config_description = {
            'Practice one rotation': 'Use skills and switch back once without requiring an enemy.',
        }

    def team(self, frame):
        # The active character is hidden. Identify both reserves independently
        # since the outgoing character can occupy either portrait slot.
        slots = {}
        for slot, y in enumerate(TEAM_Y):
            box = Box(1145, y - 28, 60, 56)
            matches = [name for name in NEXT_MEMBER if self.find_one('team_' + name, frame=frame, box=box)]
            if len(matches) != 1 or matches[0] in slots:
                return None
            slots[matches[0]] = slot
        active, = NEXT_MEMBER.keys() - slots.keys()
        return active, slots

    def ready(self, frame):
        return super().ready(frame) and self.team(frame) is not None

    def action_frame(self, active, deadline, practice, entering=False):
        # A transient occlusion must neither trigger more taps nor end a fight
        # immediately. Require two observations before engaging or resuming.
        seen = not entering
        until = min(deadline, monotonic() + (12 if entering else 2))
        while monotonic() < until:
            frame = self.combat_frame()
            current, slots = self.team(frame)
            if current != active:
                raise RuntimeError('Unexpected active character')
            if monotonic() >= until:
                return None
            if practice:
                return frame, slots
            visible = enemy_visible(frame)
            if visible and seen:
                return frame, slots
            seen = visible
            self.sleep(0.12)

    def change_character(self, touch, slot, expected):
        with touch.finger(1, 1173, TEAM_Y[slot]):
            touch.hold(0.08)
        self.sleep(1.35)
        current, _ = self.team(self.combat_frame())
        if current != expected:
            raise RuntimeError('Character switch unconfirmed, stopping without retry')
        self.info_add('Confirmed switches')

    def use_button(self, touch, button, active):
        radius = 51 if button == ATTACK else 38

        def confirmed(frame):
            if pressed(frame, button, radius):
                return True
            return button != ATTACK and skill_cooldown(frame, button)

        charging = active == 'lucilla' and button == SKILL
        with touch.finger(1, *button):
            if charging:
                # Lucilla needs a charged resonance skill to build forte.
                self.wait_for_touch(touch, confirmed, 'Lucilla charge unconfirmed')
                touch.hold(1.25)
            else:
                # Feedback can arrive after release. Extending the press to
                # wait for a cloud frame can turn a basic attack into a heavy.
                touch.hold(0.12)
                frame = touch.capture.get_frame()
        if not charging:
            # Only look for the ring/cooldown here. The HUD can animate away
            # during an attack. action_frame revalidates it before any input.
            for attempt in range(9):
                if attempt:
                    self.sleep(0.04)
                    frame = self.next_frame()
                if frame is not None and frame.shape == (720, 1280, 3) and confirmed(frame):
                    break
            else:
                raise RuntimeError(f'{active} touch unconfirmed at {button}')
        self.info_add('Confirmed combat inputs')
        if button != ATTACK:
            self.sleep(0.65)

    def run(self):
        self.report = None
        self.info_clear()
        for key in ('Confirmed switches', 'Confirmed combat inputs', 'Completed rotations'):
            self.info_set(key, 0)
        touch = MuMuTouch(self.executor)
        practice = self.config.get('Practice one rotation') is True
        active, _ = self.team(self.combat_frame())
        start = active
        deadline = monotonic() + 90
        state = self.action_frame(active, deadline, practice, entering=True)
        while state:
            # Observe the previously hidden third portrait before attacking.
            _, slots = state
            target = NEXT_MEMBER[active]
            self.change_character(touch, slots[target], target)
            active = target
            buttons = (SKILL, ECHO) + (ATTACK,) * NORMAL_ATTACKS[active]
            for button in buttons:
                state = self.action_frame(active, deadline, practice)
                if not state:
                    break
                frame, _ = state
                if button != ATTACK and skill_cooldown(frame, button):
                    continue
                self.use_button(touch, button, active)
            if not state:
                break
            if active == start:
                current, _ = self.team(self.combat_frame())
                if current != start:
                    raise RuntimeError('Original character not confirmed')
                self.info_add('Completed rotations')
                if practice:
                    break
            state = self.action_frame(active, deadline, practice)
        self.report = dict(self.info)
        return self.report
