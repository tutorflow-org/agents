"""Конфигурация проекта и общие операции; без зависимостей от конкретных репозиториев."""

import json
import re
import subprocess
from contextlib import contextmanager
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
NAME = re.compile(r'[a-z0-9][a-z0-9_-]{0,63}')


class ConfigurationError(ValueError):
    pass


class Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in result:
                raise ConfigurationError('Ключи YAML должны быть уникальными строками')
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def identifier(value):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ConfigurationError('Имя: до 64 строчных латинских букв, цифр, дефисов и подчёркиваний')
    return value


def mapping(value, allowed, location):
    if not isinstance(value, dict) or set(value) - set(allowed):
        raise ConfigurationError(f'{location}: ожидается объект с полями {", ".join(allowed)}')


def load_project(path=ROOT / 'project.yaml', configured=False):
    path = Path(path).resolve()
    data = yaml.load(path.read_text(encoding='utf-8'), Loader=Loader)
    mapping(data, ['name', 'repositories', 'specifications', 'conventions'], str(path))
    if data.get('name') is not None and not isinstance(data['name'], str):
        raise ConfigurationError('name: ожидается строка или null')
    repos = data.get('repositories')
    if not isinstance(repos, dict):
        raise ConfigurationError('repositories: ожидается объект')
    if configured and not repos:
        raise ConfigurationError('Сначала заполните repositories в конфигурации проекта')
    paths = []
    for name, repo in repos.items():
        identifier(name)
        mapping(repo, ['description', 'path', 'url', 'ref', 'prepare', 'check'], f'repositories.{name}')
        if 'description' in repo and (not isinstance(repo['description'], str) or not repo['description'].strip()):
            raise ConfigurationError(f'{name}.description: ожидается непустая строка')
        if not isinstance(repo.get('path'), str) or not repo['path'].strip():
            raise ConfigurationError(f'{name}.path: требуется путь')
        for key in ('url', 'ref'):
            if repo.get(key) is not None and (not isinstance(repo[key], str) or not repo[key].strip()):
                raise ConfigurationError(f'{name}.{key}: ожидается непустая строка или null')
        for key in ('prepare', 'check'):
            commands = repo.get(key, [])
            if not isinstance(commands, list) or any(
                not isinstance(command, list) or not command or
                any(not isinstance(arg, str) or not arg for arg in command) for command in commands
            ):
                raise ConfigurationError(f'{name}.{key}: нужны списки аргументов команд')
        target = (path.parent / repo['path']).resolve()
        if any(target.is_relative_to(other) or other.is_relative_to(target) for other in paths):
            raise ConfigurationError('Пути репозиториев не должны совпадать или включать друг друга')
        paths.append(target)
    conventions = data.get('conventions')
    if conventions is not None and (not isinstance(conventions, str) or conventions not in repos):
        raise ConfigurationError('conventions: требуется ID репозитория из repositories или null')
    specs = data.get('specifications')
    if specs is not None:
        mapping(specs, ['repository', 'directory'], 'specifications')
        if not isinstance(specs.get('repository'), str) or specs['repository'] not in repos:
            raise ConfigurationError('specifications.repository: неизвестный репозиторий')
        raw_directory = specs.get('directory')
        if not isinstance(raw_directory, str) or not raw_directory.strip():
            raise ConfigurationError('specifications.directory: требуется относительный путь внутри репозитория')
        directory = Path(raw_directory)
        if directory.is_absolute() or '..' in directory.parts:
            raise ConfigurationError('specifications.directory: требуется относительный путь внутри репозитория')
    return path, data


def repo_path(config, repo):
    return (config.parent / repo['path']).resolve()


def git(path, *args, check=True):
    result = subprocess.run(['git', '--no-optional-locks', '-C', str(path), *args],
                            capture_output=True, text=True)
    if check and result.returncode:
        raise ConfigurationError(f'{path}: {result.stderr.strip()}')
    return result


def resolve_reference(path, ref=None):
    requested = ref or 'HEAD'
    result = git(path, 'rev-parse', '--verify', '--end-of-options', f'{requested}^{{commit}}', check=False)
    if result.returncode and ref:
        # После clone нестандартная ветка может существовать только как remote-tracking ref.
        candidates = [value for value in git(path, 'for-each-ref', '--format=%(refname)', 'refs/remotes').stdout.splitlines()
                      if value.endswith('/' + ref)]
        if len(candidates) == 1:
            requested = candidates[0]
            result = git(path, 'rev-parse', '--verify', '--end-of-options', f'{requested}^{{commit}}', check=False)
    if result.returncode:
        raise ConfigurationError(f'{path}: ревизия {ref or "HEAD"} отсутствует или неоднозначна')
    commit = result.stdout.strip()
    symbolic = git(path, 'rev-parse', '--symbolic-full-name', '--verify', '--end-of-options', requested, check=False).stdout.strip()
    return symbolic or commit, commit


def revision(path, ref=None):
    return resolve_reference(path, ref)[1]


def verify_repository(path, url=None):
    top = git(path, 'rev-parse', '--show-toplevel').stdout.strip()
    if Path(top).resolve() != path.resolve():
        raise ConfigurationError(f'{path}: требуется корень самостоятельной рабочей копии')
    if url is not None:
        origin = git(path, 'remote', 'get-url', 'origin').stdout.strip()
        if origin.rstrip('/').removesuffix('.git') != url.rstrip('/').removesuffix('.git'):
            raise ConfigurationError(f'{path}: origin не совпадает с конфигурацией')


def run_commands(path, commands):
    for command in commands:
        result = subprocess.run(command, cwd=path, capture_output=True, text=True)
        if result.returncode:
            raise ConfigurationError(f'{path}: команда {command[0]} завершилась с кодом {result.returncode}\n'
                                     f'{(result.stdout + result.stderr)[-3000:]}')


def save(path, data):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


@contextmanager
def task_lock(home, name):
    parent = home / '.workspaces'
    if parent.is_symlink():
        raise ConfigurationError('Каталог рабочих копий не должен быть символьной ссылкой')
    parent.mkdir(exist_ok=True)
    lock = parent / f'.lock-{identifier(name)}'
    try:
        lock.mkdir()
    except FileExistsError:
        raise ConfigurationError('С задачей уже работает другая команда; проверьте блокировку') from None
    try:
        yield
    finally:
        lock.rmdir()


def print_result(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))
