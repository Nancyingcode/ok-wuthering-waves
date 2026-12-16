"""Cloud Android character registry and per-encounter source snapshots."""

import ast
import inspect
import sys
from contextlib import ExitStack, contextmanager
from types import ModuleType
from uuid import uuid4

from src.char.CustomCharLoader import (CloudTeam, TEAM_CODE_MODE_BUILTIN, TEAM_CODE_MODE_IMPORT,
                                       get_team_char_file, read_builtin_char_code, read_team_import_code,
                                       read_team_manifest, team_transaction, validate_cloud_manifest)
from src.combat.android_char.BaseChar import BaseChar
from src.combat.android_char.Hiyuki import Hiyuki
from src.combat.android_char.Lucilla import Lucilla
from src.combat.android_char.Suisui import Suisui
from src.combat.android_char.Verina import Verina

CHARACTERS = {cls.__name__: cls for cls in (Hiyuki, Lucilla, Suisui, Verina)}


def validate_source(code, name):
    # Preview accepts an explicit Android base import (including an alias).
    # Resolving the actual class must wait until the trusted run.
    tree = ast.parse(code, filename=f'{name}.py')
    bases = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and not node.level:
            for alias in node.names:
                if alias.name not in ('BaseChar', name):
                    continue
                if node.module in ('src.combat.android_char', f'src.combat.android_char.{alias.name}'):
                    bases.add(alias.asname or alias.name)
        if isinstance(node, ast.ClassDef) and node.name == name:
            if any(isinstance(base, ast.Name) and base.id in bases for base in node.bases):
                return
    raise ValueError(f'{name}.py: expected Android {name} or BaseChar')


@team_transaction
def snapshot(slots):
    team = CloudTeam(tuple(member.capitalize() for member in slots))
    manifest = read_team_manifest(team)
    validate_cloud_manifest(manifest, team)
    mode = manifest.get('code_mode', TEAM_CODE_MODE_BUILTIN)
    if mode not in (TEAM_CODE_MODE_BUILTIN, TEAM_CODE_MODE_IMPORT):
        raise ValueError('Invalid cloud Android code mode')
    sources = {}
    for name in team:
        path = get_team_char_file(team, name)
        code = path.read_text(encoding='utf-8')
        if mode == TEAM_CODE_MODE_BUILTIN:
            if code != read_builtin_char_code(CHARACTERS[name]):
                raise ValueError(f'{name}: built-in code mismatch')
            continue
        if code != read_team_import_code(team, name):
            raise ValueError(f'{name}: imported code mismatch')
        validate_source(code, name)
        sources[name] = compile(code, str(path), 'exec')
    return team, sources


def _resolve_class(module, name):
    cls = getattr(module, name, None)
    if not isinstance(cls, type) or not issubclass(cls, BaseChar) or cls.__module__ != module.__name__:
        raise ValueError(f'{name}: invalid Android character class')
    if cls.__name__ != name or any(issubclass(cls, base) for other, base in CHARACTERS.items() if other != name):
        raise ValueError(f'{name}: wrong Android character')
    perform = cls.do_perform
    deferred = inspect.iscoroutinefunction(perform) or inspect.isgeneratorfunction(perform)
    if not callable(perform) or perform is BaseChar.do_perform or deferred or inspect.isasyncgenfunction(perform):
        raise ValueError(f'{name}: synchronous do_perform required')
    # PC reference teams can declare their shared version at module scope.
    if hasattr(module, 'PACKAGE_ID'):
        if cls.PACKAGE_ID is not None and cls.PACKAGE_ID != module.PACKAGE_ID:
            raise ValueError(f'{name}: conflicting PACKAGE_ID')
        cls.PACKAGE_ID = module.PACKAGE_ID
    if cls.PACKAGE_ID is not None and (not isinstance(cls.PACKAGE_ID, str) or not cls.PACKAGE_ID.strip()):
        raise ValueError(f'{name}: invalid PACKAGE_ID')
    return cls


@contextmanager
def load_characters(slots, request):
    team, sources = snapshot(slots)
    classes = {}
    members = {}
    state = {}
    with ExitStack() as cleanup:
        # A fresh namespace per run also isolates module-level rotation state.
        for name in team:
            cls = CHARACTERS[name]
            if sources:
                module = ModuleType(f'android_cloud_{name}_{uuid4().hex}')
                module.__file__ = sources[name].co_filename
                sys.modules[module.__name__] = module
                cleanup.callback(sys.modules.pop, module.__name__, None)
                exec(sources[name], module.__dict__)
                cls = _resolve_class(module, name)
            classes[name.lower()] = cls
        if len({cls.PACKAGE_ID for cls in classes.values()}) != 1:
            raise ValueError('Cloud Android PACKAGE_ID mismatch')
        cleanup.callback(state.clear)
        cleanup.callback(members.clear)
        for name, cls in classes.items():
            members[name] = cls(name, members, state, request)
            cleanup.callback(members[name].on_combat_end)
        yield members
