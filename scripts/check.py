"""Проверяет конфигурацию, скиллы и локальные ссылки домашней репы без сетевых обращений."""

import argparse
import re

import yaml

from common import ROOT, ConfigurationError, Loader, load_project, print_result


def check(root=ROOT, config=None):
    errors = []
    configured = False
    try:
        _, project = load_project(config or root / 'project.yaml')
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
    for path in [*root.glob('*.md'), *skills.rglob('*.md')]:
        for target in re.findall(r'\[[^\]]+\]\(([^)\s]+)\)', path.read_text(encoding='utf-8')):
            if not target.startswith(('https://', 'http://', 'mailto:', '#')) and not (path.parent / target.split('#')[0]).exists():
                errors.append(f'{path.relative_to(root)}: не найдена ссылка {target}')
    return {'ok': not errors, 'configured': configured, 'errors': errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=ROOT / 'project.yaml')
    args = parser.parse_args()
    result = check(config=args.config)
    print_result(result)
    return int(not result['ok'])


if __name__ == '__main__':
    raise SystemExit(main())
