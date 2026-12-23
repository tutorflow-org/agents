"""Git worktree для изолированных задач и закреплённых спецификаций.

create фиксирует базовые коммиты и выполняет prepare выбранных копий кода.
Подключённый репозиторий спецификаций добавляется автоматически в detached HEAD.
Репозиторий общих соглашений также закрепляется отдельной копией для чтения.
ID документов разрешаются по YAML на выбранном коммите; незакоммиченные правки
исходной копии в снимок не входят. При изменённой исходной копии спецификаций
требуется явный --spec-ref. Готовность требований к реализации не проверяется.

Состояние: .workspaces/TASK/task.json рядом с конфигурацией. Содержит привязки
и команды, без текста требований. Изменение конфига не меняет созданную задачу.
Файл состояния вручную не редактируется. После частичного сбоя он сохраняется.
Удаление допускает повтор после сбоя; ветки сохраняются.

Глобальный --config указывается перед операцией. Результат: JSON; код 0 — успех,
1 — ошибка. Проверка аргументов argparse возвращает код 2.
"""

import argparse
import json
from pathlib import Path

import yaml

from common import (ROOT, ConfigurationError, Loader, git, identifier, load_project, mapping,
                    print_result, repo_path, resolve_reference, revision, run_commands, save, task_lock,
                    verify_repository)


def find_requirements(source, commit, directory, identifiers):
    found = {}
    paths = git(source, 'ls-tree', '-rz', '--name-only', commit, '--', directory).stdout.split('\0')
    for path in paths:
        if Path(path).suffix not in {'.yaml', '.yml'}:
            continue
        data = yaml.load(git(source, 'show', f'{commit}:{path}').stdout, Loader=Loader)
        key = data.get('id') if isinstance(data, dict) else None
        if not isinstance(key, str):
            continue
        if key in found:
            raise ConfigurationError(f'В выбранной ревизии повторяется ID {key}')
        found[key] = path
    missing = set(identifiers) - set(found)
    if missing:
        raise ConfigurationError(f'В выбранной ревизии не найдены: {", ".join(sorted(missing))}')
    return {key: found[key] for key in identifiers}


def task_path(config, name):
    path = config.parent / '.workspaces' / identifier(name)
    if path.parent.is_symlink() or path.is_symlink():
        raise ConfigurationError('Рабочая копия задачи не должна быть символьной ссылкой')
    return path


def create(config, name, selected, requirements=(), spec_ref=None, prepare=True):
    config, project = load_project(config, configured=True)
    target = task_path(config, name)
    if target.exists():
        raise ConfigurationError('Задача уже существует; используйте status или prepare для продолжения')
    selected = list(dict.fromkeys(selected))
    specs = project.get('specifications')
    conventions = project.get('conventions')
    if (requirements or spec_ref) and specs is None:
        raise ConfigurationError('Для требований и --spec-ref подключите specifications в конфигурации')
    if specs and specs['repository'] not in selected:
        selected.append(specs['repository'])
    if conventions and conventions not in selected:
        selected.append(conventions)
    if not selected or set(selected) - set(project['repositories']):
        raise ConfigurationError('Выберите известные репозитории из конфигурации')
    records = {}
    for key in selected:
        repo = project['repositories'][key]
        source = repo_path(config, repo)
        verify_repository(source, repo.get('url'))
        is_specs = specs is not None and key == specs['repository']
        if git(source, 'status', '--porcelain').stdout.strip() and not (is_specs and spec_ref):
            hint = '; для прежней версии спецификаций задайте --spec-ref явно' if is_specs else ''
            raise ConfigurationError(f'{key}: исходная копия содержит несохранённые изменения{hint}')
        ref = spec_ref if is_specs and spec_ref else repo.get('ref')
        base_ref, commit = resolve_reference(source, ref)
        branch = None if is_specs or key == conventions else f'work/{identifier(name)}'
        if branch and git(source, 'show-ref', '--verify', f'refs/heads/{branch}', check=False).returncode == 0:
            raise ConfigurationError(f'{key}: ветка {branch} уже существует')
        records[key] = {'source': str(source), 'base': commit, 'base_ref': base_ref,
                        'branch': branch, 'specifications': is_specs,
                        'prepare': repo.get('prepare', []), 'check': repo.get('check', [])}
    binding = None
    if specs:
        key = specs['repository']
        record = records[key]
        binding = {'repository': key, 'commit': record['base'], 'directory': specs['directory'],
                   'documents': find_requirements(record['source'], record['base'], specs['directory'], requirements)}
    target.mkdir()
    state = {'name': name, 'config': str(config), 'repositories': records,
             'specifications': binding,
             'conventions': {'repository': conventions, 'commit': records[conventions]['base']} if conventions else None,
             'created': False, 'prepared': False}
    save(target / 'task.json', state)
    # При сбое сохраняем состояние для диагностики и адресной уборки; чужие копии не затрагиваем.
    for key, record in records.items():
        args = ['worktree', 'add']
        args += ['-b', record['branch']] if record['branch'] else ['--detach']
        git(record['source'], *args, str(target / key), record['base'])
    state['created'] = True
    save(target / 'task.json', state)
    if prepare:
        prepare_task(config, name)
    return status(config, name)


def load_task(config, name):
    target = task_path(Path(config).resolve(), name)
    marker = target / 'task.json'
    if marker.is_symlink():
        raise ConfigurationError('Файл состояния не должен быть символьной ссылкой')
    state = json.loads(marker.read_text(encoding='utf-8'))
    mapping(state, ['name', 'config', 'repositories', 'specifications', 'conventions', 'created', 'prepared'], 'task.json')
    if (state.get('name') != name or state.get('config') != str(Path(config).resolve()) or
            not isinstance(state.get('repositories'), dict) or
            not isinstance(state.get('created'), bool) or not isinstance(state.get('prepared'), bool)):
        raise ConfigurationError('Некорректное состояние задачи')
    for key, record in state['repositories'].items():
        identifier(key)
        fields = ['source', 'base', 'base_ref', 'branch', 'specifications', 'prepare', 'check']
        mapping(record, fields, f'task.json.repositories.{key}')
        if set(record) != set(fields) or any(not isinstance(record[field], str) for field in ('source', 'base', 'base_ref')):
            raise ConfigurationError('Неполная привязка рабочей копии')
    return target, state


def verify_worktree(path, record):
    if path.is_symlink():
        raise ConfigurationError('Рабочая копия не должна быть символьной ссылкой')
    verify_repository(path)
    actual = Path(git(path, 'rev-parse', '--git-common-dir').stdout.strip())
    expected = Path(git(record['source'], 'rev-parse', '--git-common-dir').stdout.strip())
    if (path / actual).resolve() != (Path(record['source']) / expected).resolve():
        raise ConfigurationError(f'{path}: копия принадлежит другому репозиторию')
    branch = git(path, 'symbolic-ref', '--short', 'HEAD', check=False).stdout.strip() or None
    if branch != record['branch']:
        raise ConfigurationError(f'{path}: ветка изменена относительно состояния задачи')
    if record['branch'] is None and (revision(path) != record['base'] or git(path, 'status', '--porcelain').stdout.strip()):
        raise ConfigurationError('Закреплённая копия задачи изменена относительно зафиксированной редакции')


def status(config, name):
    target, state = load_task(config, name)
    for key, record in state['repositories'].items():
        path = target / key
        if not path.exists():
            if state['created']:
                raise ConfigurationError(f'{key}: рабочая копия потеряна')
            continue
        verify_worktree(path, record)
    return {'ok': True, 'path': str(target), **state}


def prepare_task(config, name):
    target, state = load_task(config, name)
    if not state['created']:
        raise ConfigurationError('Создание не завершено; проверьте состояние и удалите неполную задачу')
    for key, record in state['repositories'].items():
        verify_worktree(target / key, record)
        if record['branch'] is not None:
            run_commands(target / key, record['prepare'])
    state['prepared'] = True
    save(target / 'task.json', state)
    return status(config, name)


def check_task(config, name):
    target, state = load_task(config, name)
    status(config, name)
    if not state['created']:
        raise ConfigurationError('Создание задачи не завершено')
    for key, record in state['repositories'].items():
        run_commands(target / key, record['check'])
    status(config, name)
    return {'ok': True, 'name': name, 'checked': list(state['repositories'])}


def remove(config, name):
    target, state = load_task(config, name)
    known = {'task.json', *state['repositories']}
    if {path.name for path in target.iterdir()} - known:
        raise ConfigurationError('В каталоге задачи есть дополнительные файлы; сохраните их перед удалением')
    for key, record in state['repositories'].items():
        path = target / key
        if not path.exists():
            if state['created']:
                raise ConfigurationError(f'{key}: рабочая копия потеряна')
            continue
        verify_worktree(path, record)
        if git(path, 'status', '--porcelain').stdout.strip():
            raise ConfigurationError(f'{key}: есть несохранённые изменения')
        if record['branch'] is not None and git(record['source'], 'merge-base', '--is-ancestor',
                                               revision(path), record['base_ref'], check=False).returncode:
            raise ConfigurationError(f'{key}: коммиты ещё не входят в базовую ветку; копия сохранена')
    state['created'] = False
    save(target / 'task.json', state)
    for key, record in state['repositories'].items():
        if (target / key).exists():
            git(record['source'], 'worktree', 'remove', str(target / key))
    (target / 'task.json').unlink()
    target.rmdir()
    return {'ok': True, 'removed': name, 'branches': 'Сохранены; удаление веток выполняется отдельно'}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', default=ROOT / 'project.yaml', type=Path, metavar='PATH', help='Конфигурация; по умолчанию project.yaml домашней репы')
    sub = parser.add_subparsers(dest='action', required=True)
    make = sub.add_parser('create', help='Создать задачу и подготовить выбранные репозитории', description='Создаёт ветки кода, закрепляет спецификации и выполняет prepare. При сбое подготовки задача сохраняется.')
    make.add_argument('name', metavar='TASK', help='Имя задачи: до 64 строчных латинских букв, цифр, дефисов и подчёркиваний; первый символ — буква или цифра')
    make.add_argument('repositories', nargs='+', metavar='REPOSITORY', help='Один или несколько ID репозиториев из конфигурации')
    make.add_argument('--requirement', action='append', default=[], metavar='ID', help='ID документа на выбранной ревизии; параметр можно повторять. Для работы без требований не нужен')
    make.add_argument('--spec-ref', metavar='REF', help='Ветка, тег или коммит спецификаций; иначе ref из конфигурации. В состоянии сохраняется полный коммит')
    make.add_argument('--no-prepare', action='store_true', help='Создать копии без выполнения команд prepare')
    actions = {
        'status': 'Показать пути, ревизии и состояние существующей задачи',
        'prepare': 'Повторить сохранённые команды подготовки кода после сбоя',
        'check': 'Выполнить сохранённые команды проверок всех копий и проверить привязки',
        'remove': 'Удалить управляемые чистые копии с коммитами в базовой ветке; сохранить ветки',
    }
    for action, description in actions.items():
        command = sub.add_parser(action, help=description, description=description)
        command.add_argument('name', metavar='TASK', help='Имя существующей задачи')
    args = parser.parse_args()
    try:
        config = args.config.resolve()
        with task_lock(config.parent, args.name):
            if args.action == 'create':
                result = create(config, args.name, args.repositories, args.requirement, args.spec_ref, not args.no_prepare)
            else:
                result = {'status': status, 'prepare': prepare_task, 'check': check_task, 'remove': remove}[args.action](config, args.name)
    except (ValueError, OSError, yaml.YAMLError) as error:
        result = {'ok': False, 'error': str(error)}
    print_result(result)
    return int(not result['ok'])


if __name__ == '__main__':
    raise SystemExit(main())
