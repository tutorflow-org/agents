"""Подготовка репозиториев из конфигурации проекта.

Сначала создаются отсутствующие копии, затем выполняются команды prepare.
--check проверяет наличие копий и ревизий без клонирования и prepare.
Существующие копии не обновляются и не переключаются автоматически.
Изменённые копии исключаются из prepare. Встроенной установки хуков нет.
Результат: JSON; код 0 — успешно, 1 — ошибка или неполная подготовка.
"""

import argparse
import subprocess

import yaml

from common import (ROOT, ConfigurationError, git, load_project, print_result,
                    repo_path, revision, run_commands, verify_repository)


def setup(config, check=False):
    config, project = load_project(config, configured=True)
    results = []
    for name, repo in project['repositories'].items():
        path = repo_path(config, repo)
        try:
            if not path.exists():
                if check or not repo.get('url'):
                    raise ConfigurationError('Рабочая копия отсутствует; для клонирования нужен url')
                path.parent.mkdir(parents=True, exist_ok=True)
                result = subprocess.run(['git', 'clone', '--', repo['url'], str(path)],
                                        capture_output=True, text=True)
                if result.returncode:
                    raise ConfigurationError(result.stderr.strip())
                if repo.get('ref'):
                    git(path, 'checkout', '--detach', revision(path, repo['ref']))
            verify_repository(path, repo.get('url'))
            commit = revision(path, repo.get('ref'))
            if revision(path) != commit:
                raise ConfigurationError('HEAD отличается от заданной ревизии; существующая копия не переключена')
            results.append({'repository': name, 'path': str(path), 'ok': True, 'commit': commit,
                            'prepared': False})
        except (ValueError, OSError) as error:
            results.append({'repository': name, 'path': str(path), 'ok': False, 'error': str(error)})
    # Сначала должны появиться все рабочие копии: prepare может обращаться к соседнему репозиторию.
    if not check:
        for item in results:
            if not item['ok']:
                continue
            repo = project['repositories'][item['repository']]
            path = repo_path(config, repo)
            try:
                if git(path, 'status', '--porcelain').stdout.strip():
                    raise ConfigurationError('Рабочая копия изменена; подготовка пропущена')
                run_commands(path, repo.get('prepare', []))
                item['prepared'] = True
            except (ValueError, OSError) as error:
                item.update(ok=False, error=str(error))
    return {'ok': all(item['ok'] for item in results), 'repositories': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', default=ROOT / 'project.yaml', metavar='PATH', help='Конфигурация; по умолчанию project.yaml домашней репы. Пути считаются относительно неё')
    parser.add_argument('--check', action='store_true', help='Проверить наличие репозиториев и ревизий без выполнения prepare')
    args = parser.parse_args()
    try:
        result = setup(args.config, args.check)
    except (ValueError, OSError, yaml.YAMLError) as error:
        result = {'ok': False, 'error': str(error)}
    print_result(result)
    return int(not result['ok'])


if __name__ == '__main__':
    raise SystemExit(main())
