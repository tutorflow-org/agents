"""Проверка конфигурации, скиллов, шаблонов публикаций и локальных Markdown-ссылок.

Сетевых обращений и подготовки подключённых репозиториев нет.
Пустой конфиг допустим: configured=false не означает готовность продукта.
Подключённые соглашения проверяются, если их локальная копия существует.
conventions_checked показывает факт проверки, а не готовность окружения.
Результат: JSON; код 0 — успешно, 1 — найдены ошибки.
"""

import argparse
import re

import yaml

from common import ROOT, ConfigurationError, Loader, load_project, print_result, repo_path


def check(root=ROOT, config=None):
    errors = []
    configured = False
    project = None
    try:
        project_config, project = load_project(config or root / 'project.yaml')
        configured = bool(project['repositories'])
    except (ValueError, OSError, yaml.YAMLError) as error:
        errors.append(str(error))
    skills = root / '.agents/skills'
    if not skills.is_dir():
        errors.append('Нет каталога скиллов')
    for folder in sorted(skills.iterdir()) if skills.is_dir() else []:
        if not folder.is_dir():
            continue
        try:
            if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', folder.name) or len(folder.name) > 64:
                raise ConfigurationError('Имя скилла: строчные латинские буквы, цифры и дефисы, до 64 символов')
            text = (folder / 'SKILL.md').read_text(encoding='utf-8')
            parts = text.split('---', 2)
            if len(parts) != 3 or parts[0].strip() or not parts[2].strip():
                raise ConfigurationError('Требуются frontmatter и содержимое скилла')
            data = yaml.load(parts[1], Loader=Loader)
            if (not isinstance(data, dict) or data.get('name') != folder.name or
                    not isinstance(data.get('description'), str) or not data['description'].strip()):
                raise ConfigurationError('Неверные name или description')
        except (ValueError, OSError, yaml.YAMLError) as error:
            errors.append(f'{folder.name}: {error}')
    errors.extend(check_publications(root, skills.rglob('*.md')))
    conventions_checked = False
    if project is not None and project.get('conventions'):
        name = project['conventions']
        path = repo_path(project_config, project['repositories'][name])
        if path.is_dir():
            conventions_checked = True
            errors.extend(f'conventions({name}): {error}' for error in check_publications(path))
    return {'ok': not errors, 'configured': configured, 'conventions_checked': conventions_checked, 'errors': errors}


def check_publications(root, extra_files=()):
    errors = []
    github = root / '.github'
    for path in (github / 'ISSUE_TEMPLATE').glob('*.md'):
        try:
            parts = path.read_text(encoding='utf-8').split('---', 2)
            if len(parts) != 3 or parts[0].strip() or not parts[2].strip():
                raise ConfigurationError('Требуются frontmatter и содержимое шаблона Issue')
            meta = yaml.load(parts[1], Loader=Loader)
            if not isinstance(meta, dict) or any(not isinstance(meta.get(key), str) or not meta[key].strip() for key in ('name', 'about')):
                raise ConfigurationError('Требуются непустые name и about')
        except (ValueError, OSError, yaml.YAMLError) as error:
            errors.append(f'{path.relative_to(root)}: {error}')
    for path in [*root.glob('*.md'), *github.rglob('*.md'), *extra_files]:
        for target in re.findall(r'\[[^\]]+\]\(([^)\s]+)\)', path.read_text(encoding='utf-8')):
            if not target.startswith(('https://', 'http://', 'mailto:', '#')) and not (path.parent / target.split('#')[0]).exists():
                errors.append(f'{path.relative_to(root)}: не найдена ссылка {target}')
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', default=ROOT / 'project.yaml', metavar='PATH', help='Конфигурация проекта; по умолчанию project.yaml домашней репы')
    args = parser.parse_args()
    result = check(config=args.config)
    print_result(result)
    return int(not result['ok'])


if __name__ == '__main__':
    raise SystemExit(main())
