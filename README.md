# Agents

Домашний репозиторий проекта: подготовка независимых репозиториев, рабочие копии задач и общие скиллы workflow и debug.

## Подготовка

Нужны Git, Python 3 и uv. Заполните `project.yaml` по `examples/project.yaml`: пути считаются относительно файла конфигурации, имена репозиториев произвольны. `description` кратко описывает назначение репозитория. Команды `prepare` и `check` выполняются из его корня как списки аргументов, без неявного shell.

```bash
uv run --with-requirements scripts/requirements.txt python scripts/check.py
uv run --with-requirements scripts/requirements.txt python scripts/setup.py --check
uv run --with-requirements scripts/requirements.txt python scripts/setup.py
```

Первая команда проверяет домашнюю репу и формат конфигурации. Вторая проверяет наличие подключённых копий и ревизий, не выполняя `prepare`. Третья клонирует отсутствующие копии с заданным URL и выполняет команды подготовки. Существующие копии не обновляются и не переключаются автоматически; собственные хуки и глобальные настройки не меняются. Запуск сервисов задаётся отдельной задачей.

Пустая конфигурация намеренно не подключена к продукту: проверка формата проходит, setup просит заполнить репозитории. Зависимости конкретного продукта определяются его командами подготовки.

## Задачи

```bash
uv run --with-requirements scripts/requirements.txt python scripts/workspace.py create change-name repository-id --requirement BR-001
uv run --with-requirements scripts/requirements.txt python scripts/workspace.py status change-name
uv run --with-requirements scripts/requirements.txt python scripts/workspace.py check change-name
```

Замените `repository-id` именем из конфигурации. Можно выбрать несколько репозиториев и передать несколько `--requirement`. `--spec-ref` выбирает коммит, ветку или тег спецификаций; в задаче сохраняется полный коммит. Их рабочая копия создаётся в detached HEAD. Ссылки на документы разрешаются по полю `id` в YAML выбранного каталога на этой ревизии.

`create` выполняет `prepare` выбранных копий кода; `--no-prepare` пропускает этот шаг. После сбоя подготовки используйте `prepare change-name`. `check` запускает сохранённые команды проверок всех подключённых копий. Состояние хранится в `.workspaces/<задача>/task.json` и не содержит текста требований.

`remove change-name` удаляет только управляемые чистые копии с сохранёнными в базовой ветке коммитами. Ветки сохраняются. Рабочие копии используют локальные Git-объекты; для истории не требуется постоянный доступ к хостингу.

Все скрипты поддерживают `--config путь/к/project.yaml`. Тогда домашний каталог и `.workspaces/` определяются расположением этого файла. Синтаксис отдельных команд: `--help`.

## Структура

```text
.
├── project.yaml        Конфигурация конкретного проекта
├── examples/           Пример конфигурации
├── scripts/            Подготовка, рабочие копии и проверки
└── .agents/skills/     Workflow и debug
```

## Проверки инструментов

```bash
uv run --with-requirements scripts/requirements.txt python -m unittest discover -s scripts -p 'test_*.py'
```
