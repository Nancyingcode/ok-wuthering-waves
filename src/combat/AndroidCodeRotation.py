"""Execute trusted character turns using only the single encounter's guarded actions."""

from src.combat.AndroidEnergy import Energy, concerto, intro_prompt, resonance
from src.combat.AndroidRotation import ATTACK, ECHO, LIBERATION, SKILL, STRATEGIES, next_member


class TurnFinished(Exception):
    """A transformation or unconfirmed input ends this turn without replaying it."""


class AndroidCodeRotation:
    def __init__(self, task, touch, practice, use_liberation):
        self.task = task
        self.touch = touch
        self.practice = practice
        self.use_liberation = use_liberation
        self.current = None
        self.pending_heavy = set()
        self.complete = True

    def run(self, members, start, state, deadline):
        self.deadline = deadline
        task = self.task
        rotation = task.lineup.rotation
        active = start
        self.target = next_member(rotation, start)
        visited = set()
        while state:
            frame, slots = state
            task.change_character(self.touch, slots[self.target], active, self.target,
                                  self.deadline, self.practice, before=frame)
            task.log_info(f'Android code switch confirmed: {active} -> {self.target}')
            active = self.target
            visited.add(active)
            self.current = members[active]
            self.target = None
            try:
                self.current.do_perform()
            except TurnFinished:
                self.target = next_member(rotation, active)
            finally:
                self.current = None
            task.require_combat_time(self.deadline, 0)
            if not self.target:
                raise ValueError(f'{active}: do_perform must request a switch')
            # A short return to the opener need not complete a whole team cycle.
            if active == start and len(visited) == len(rotation):
                if task.team(task.combat_frame())[0] != start:
                    raise RuntimeError('Original character not confirmed')
                if self.complete:
                    task.info_add('Completed rotations')
                if self.practice:
                    return 'Practice complete', 'Original character restored'
                self.complete = True
                visited.clear()
            state = task.action_frame(active, self.deadline, self.practice, switching=True)
            if state and STRATEGIES[active].transformed(state[0]):
                state = task.finish_transformation(self.touch, state, self.deadline, self.practice, active=active)
        return 'Timeout', 'Combat time limit'

    def request(self, member, operation, value=None):
        task = self.task
        if member is not self.current or self.target is not None:
            raise RuntimeError('Action outside active character turn')
        task.require_combat_time(self.deadline, 0)
        active = member.name
        rotation = task.lineup.rotation
        if operation == 'switch':
            target = next_member(rotation, active) if value is None else value
            if target not in rotation or target == active:
                raise ValueError(f'{active}: invalid switch target {target}')
            self.target = target
            return
        if operation == 'liberation' and not self.use_liberation:
            return False
        state = task.action_frame(active, self.deadline, self.practice)
        if not state:
            task.require_combat_time(self.deadline, 0.01)
            raise RuntimeError('Missing combat frame')
        frame, slots = state
        strategy = STRATEGIES[active]
        if operation == 'concerto':
            return concerto(frame) is Energy.READY
        if operation == 'energy':
            return resonance(frame)
        if operation == 'intro':
            return intro_prompt(frame, slots[value]) is Energy.READY
        if operation == 'form':
            return strategy.transformed(frame)
        if operation == 'skill_ready':
            return not strategy.transformed(frame) and strategy.action(frame, (SKILL,), 0, self.practice) is not None
        if strategy.transformed(frame):
            task.finish_transformation(self.touch, state, self.deadline, self.practice, active=active)
            raise TurnFinished
        if operation == 'dodge':
            return task.dodge(self.touch, active, self.deadline)
        if active in self.pending_heavy and not strategy.heavy_prompt(frame):
            self.pending_heavy.remove(active)
        if operation == 'liberation':
            if value not in ('first', 'any'):
                raise ValueError(f'{active}: invalid Liberation phase')
            buttons = (LIBERATION, ATTACK) if value == 'first' else (LIBERATION,)
            action = strategy.action(frame, buttons, 0, self.practice, resonance_ready=resonance(frame) is Energy.READY)
            if not action:
                return False
            task.log_info(f'Android code {active}: liberation, finisher={action.finisher}')
            task.cast_liberation(self.touch, active, self.deadline, finisher=action.finisher)
            return True
        button = {'attack': ATTACK, 'heavy': ATTACK, 'skill': SKILL, 'echo': ECHO}[operation]
        combo = operation == 'attack' and value[0] > 0
        buttons = (ATTACK, ATTACK) if combo else (button,)
        action = strategy.action(frame, buttons, len(buttons) - 1, self.practice)
        if not action:
            return False
        heavy = action.heavy and active not in self.pending_heavy
        if operation == 'heavy' and not heavy:
            return False
        if operation == 'attack' and not value[1]:
            heavy = False
        task.require_combat_time(self.deadline, 0.11)
        confirmed = task.use_button(self.touch, button, active, heavy=heavy,
                                    before=None if self.practice else frame, deadline=self.deadline,
                                    in_combo=action.in_combo)
        task.log_info(f'Android code {active}: {operation}, heavy={heavy}, confirmed={confirmed is not False}')
        if confirmed is False:
            if heavy:
                self.pending_heavy.add(active)
            self.complete = False
            raise TurnFinished
        return True
