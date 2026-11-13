"""Small English/Russian translation layer shared by the GUI and the CLI.

The GUI is built once in English.  :func:`translate_widgets` walks the widget
tree and applies the catalog below, so static labels, buttons, tabs and table
headings switch language without rebuilding the form or losing its state.
Dynamic strings (status text, dialogs, log lines) go through :func:`tr`.

The CLI keeps English as its default for stable automation.  It opts into
Russian with ``--lang ru`` or ``PROTEUS_LANG=ru``; help text, plugin/mode
listings, summaries and pipeline log messages then use the same catalog.
"""

from __future__ import annotations

from typing import Any

LANGUAGES: dict[str, str] = {"en": "English", "ru": "Русский"}
_current = "en"

# English source text -> Russian.  Entries with ``{placeholders}`` are used by
# :func:`tr`; entries without them are also used for widget-tree translation.
_RU: dict[str, str] = {
    # ---------------------------------------------------------------- header
    "Proteus — obfuscation pipeline": "Proteus — конвейер обфускации",
    "source obfuscation pipeline": "конвейер обфускации исходников",
    "Ready. Choose an input directory, a language, and a mode.":
        "Готово. Выберите входной каталог, язык и режим.",
    "Idle": "Ожидание",
    "Running build...": "Сборка выполняется...",
    "Running dry run...": "Пробный запуск...",
    "Build complete": "Сборка завершена",
    "Dry run complete": "Пробный запуск завершён",
    "Finished with errors": "Завершено с ошибками",
    "Build failed": "Сборка не удалась",
    # --------------------------------------------------------------- sidebar
    "Project": "Проект",
    "Input file or directory": "Входной файл или каталог",
    "Output directory": "Выходной каталог",
    "Folder": "Папка",
    "File": "Файл",
    "Browse": "Обзор",
    "Language": "Язык",
    "Mode": "Режим",
    "Build": "Сборка",
    "Seed": "Сид",
    "Generate": "Сгенерировать",
    "Mapping file": "Файл соответствий",
    "Mapping — {name}": "Соответствия — {name}",
    "JSON": "JSON",
    "CSV": "CSV",
    "Profiles": "Профили",
    "View": "Просмотр",
    "Run build": "Запустить сборку",
    "Dry run": "Пробный запуск",
    "Open output folder": "Открыть выходной каталог",
    "The seed and mapping are build secrets. Do not publish them with the output.":
        "Сид и файл соответствий — секреты сборки. Не публикуйте их вместе с результатом.",
    # ------------------------------------------------------------------ tabs
    "Preview": "Предпросмотр",
    "Log": "Журнал",
    "History": "История",
    "Settings": "Настройки",
    "Config & profiles": "Конфигурация и профили",
    "Passes": "Проходы",
    "Options": "Параметры",
    "Validation": "Проверка",
    # --------------------------------------------------------------- preview
    "Diff vs source": "Сравнить с исходником",
    "Copy": "Копировать",
    "Run a build or a dry run to see generated code and a diff.":
        "Запустите сборку или пробный запуск, чтобы увидеть результат и diff.",
    "No previews were produced for this build.":
        "Для этой сборки предпросмотры не созданы.",
    "No textual changes.": "Текстовых изменений нет.",
    "Cannot read {path}: {exc}": "Не удалось прочитать {path}: {exc}",
    "Copied preview to the clipboard.": "Предпросмотр скопирован в буфер обмена.",
    # ------------------------------------------------------------------- log
    "Clear log": "Очистить журнал",
    "Mapping viewer": "Просмотр соответствий",
    "Plugins": "Плагины",
    "Language plugins": "Языковые плагины",
    "ready": "готов",
    "not supported": "не поддерживается",
    "extensions": "расширения",
    "passes": "проходы",
    "reason": "причина",
    # --------------------------------------------------------------- history
    "Load settings": "Загрузить настройки",
    "Open output": "Открыть результат",
    "View mapping": "Показать соответствия",
    "Clear history": "Очистить историю",
    "When": "Когда",
    "Status": "Статус",
    "Files": "Файлы",
    "Output": "Результат",
    "dry run": "пробный запуск",
    "failed": "ошибка",
    "ok": "успешно",
    "custom": "свои",
    "file(s)": "файл(ов)",
    "{files} file(s)": "{files} файл(ов)",
    "History stores build settings and paths only (no generated code). Load settings restores the exact form state of a past build.":
        "История хранит только настройки сборки и пути (без созданного кода). "
        "«Загрузить настройки» восстанавливает состояние формы из прошлой сборки.",
    "Select a build in the history list first.":
        "Сначала выберите сборку в списке истории.",
    "This history entry has no saved settings.":
        "У этой записи истории нет сохранённых настроек.",
    "The output directory from this build no longer exists:\n{path}":
        "Выходного каталога этой сборки больше нет:\n{path}",
    "This build did not write a mapping file.":
        "Эта сборка не записала файл соответствий.",
    "Remove all build history entries?": "Удалить все записи истории сборок?",
    "Loaded build settings from {time}.": "Настройки сборки загружены: {time}.",
    # -------------------------------------------------------------- settings
    "Configuration file": "Файл конфигурации",
    "Path": "Путь",
    "Load": "Загрузить",
    "Save": "Сохранить",
    "Recent config": "Недавние конфигурации",
    "Profiles": "Профили",
    "Profile": "Профиль",
    "Apply": "Применить",
    "Save as...": "Сохранить как...",
    "Delete": "Удалить",
    "Profiles store the current form settings in ~/.proteus/gui.json. They do not contain generated output or the mapping table.":
        "Профили хранят текущие настройки формы в ~/.proteus/gui.json. "
        "Они не содержат созданный код или таблицу соответствий.",
    "Save profile": "Сохранить профиль",
    "Profile name:": "Имя профиля:",
    "Delete profile": "Удалить профиль",
    "Delete profile {name!r}?": "Удалить профиль {name}?",
    "No profile selected.": "Профиль не выбран.",
    "Saved profile: {name}": "Профиль сохранён: {name}",
    "Applied profile: {name}": "Профиль применён: {name}",
    "Deleted profile: {name}": "Профиль удалён: {name}",
    "Loaded config: {path}": "Конфигурация загружена: {path}",
    "Saved config: {path}": "Конфигурация сохранена: {path}",
    "Open Proteus config": "Открыть конфигурацию Proteus",
    "Save Proteus config": "Сохранить конфигурацию Proteus",
    "Cannot load config": "Не удалось загрузить конфигурацию",
    "Cannot save config": "Не удалось сохранить конфигурацию",
    "Cannot load build settings": "Не удалось загрузить настройки сборки",
    # ---------------------------------------------------------------- passes
    "Control-flow flattening (conservative)  [flatten]":
        "Выравнивание потока управления (осторожно)  [flatten]",
    "Identifier renaming  [rename]": "Переименование идентификаторов  [rename]",
    "Opaque predicates / dead code  [opaque]":
        "Непрозрачные предикаты / мёртвый код  [opaque]",
    "String encryption (chunked, polymorphic)  [strings]":
        "Шифрование строк (чанки, полиморфизм)  [strings]",
    "Passes run in a safe canonical order: flatten → rename → opaque → strings.":
        "Проходы выполняются в безопасном порядке: flatten → rename → opaque → strings.",
    "The plugin rejects any pass it does not implement before writing files.":
        "Плагин отклоняет неподдерживаемый проход до записи файлов.",
    # --------------------------------------------------------------- options
    "Rename": "Переименование",
    "Strings": "Строки",
    "Opaque predicates": "Непрозрачные предикаты",
    "Flattening": "Выравнивание",
    "Rename locals and parameters": "Переименовывать локальные имена и параметры",
    "Rename module functions/classes (closed world)":
        "Переименовывать функции/классы модуля (закрытый мир)",
    "Rename module variables (highest risk)":
        "Переименовывать переменные модуля (наибольший риск)",
    "Skip modules using eval/exec/globals/locals/vars":
        "Пропускать модули с eval/exec/globals/locals/vars",
    "Rename private fields/methods (Java, C#)":
        "Переименовывать приватные поля/методы (Java, C#)",
    "Rename parameters (C#)": "Переименовывать параметры (C#)",
    "Rename classes (Java, closed world)":
        "Переименовывать классы (Java, закрытый мир)",
    "Preserve names": "Сохраняемые имена",
    "Preserve patterns": "Сохраняемые шаблоны",
    "Comma-separated.  Patterns use shell globs.":
        "Через запятую. Шаблоны используют glob-синтаксис.",
    "Minimum length": "Минимальная длина",
    "Codec": "Кодек",
    "Chunk size (bytes, 0 = off)": "Размер чанка (байт, 0 = выкл.)",
    "Decoder variants": "Варианты декодера",
    "hmac: HMAC-SHA256 stream cipher (default). xor: legacy XOR + Base64. Both are reversible; neither replaces real encryption.":
        "hmac: потоковый шифр HMAC-SHA256 (по умолчанию). xor: XOR + Base64. "
        "Оба обратимы; это не заменяет настоящее шифрование.",
    "Strings are split into encrypted chunks and decoded by one of several "
    "polymorphic runtime decoders. Chunking and variants raise analysis cost "
    "but do not make a local secret unobtainable.":
        "Строки разделяются на зашифрованные чанки и собираются одним из нескольких "
        "полиморфных декодеров. Это повышает стоимость анализа, но локальный секрет "
        "по-прежнему можно извлечь.",
    "Probability (0..1)": "Вероятность (0..1)",
    "Minimum statements": "Минимум инструкций",
    # ------------------------------------------------------------- validation
    "Re-parse / compile generated files": "Повторно разбирать / компилировать результат",
    "Overwrite existing output": "Перезаписывать существующий результат",
    "Stop after the first file error": "Останавливаться после первой ошибки файла",
    "Validation command": "Команда проверки",
    "Timeout (seconds)": "Тайм-аут (секунды)",
    "The command runs with the output directory as cwd and shell=True. Only run configuration files you trust.":
        "Команда выполняется с выходным каталогом как cwd и shell=True. "
        "Запускайте только доверенные конфигурации.",
    # ---------------------------------------------------------------- dialogs
    "Invalid configuration": "Некорректная конфигурация",
    "choose an input file or directory": "выберите входной файл или каталог",
    "choose an output directory": "выберите выходной каталог",
    "input path does not exist: {path}": "входной путь не существует: {path}",
    "choose a language": "выберите язык",
    "select at least one pass": "выберите хотя бы один проход",
    "{language} supports only: {passes}; adjust the pass selection":
        "{language} поддерживает только: {passes}; измените набор проходов",
    "{label} must be an integer": "{label} должно быть целым числом",
    "{label} must be a number": "{label} должно быть числом",
    "{label} must be >= {minimum}": "{label} должно быть >= {minimum}",
    "{label} must be between {minimum} and {maximum}":
        "{label} должно быть между {minimum} и {maximum}",
    "Choose an output directory first.": "Сначала выберите выходной каталог.",
    "Output folder": "Выходной каталог",
    "The output directory does not exist yet:\n{path}\n\nRun a build to create it.":
        "Выходного каталога ещё нет:\n{path}\n\nЗапустите сборку, чтобы создать его.",
    "Cannot open folder": "Не удалось открыть каталог",
    "Build history": "История сборок",
    "Select input directory": "Выберите входной каталог",
    "Select input file": "Выберите входной файл",
    "Select output directory": "Выберите выходной каталог",
    "Select mapping file": "Выберите файл соответствий",
    "JSON mapping": "JSON-соответствия",
    "All files": "Все файлы",
    "TOML config": "TOML-конфигурация",
    "There is no mapping yet. Run a build or choose a mapping file.":
        "Соответствий пока нет. Запустите сборку или выберите файл.",
    "Mapping file not found:\n{path}": "Файл соответствий не найден:\n{path}",
    "Cannot read mapping": "Не удалось прочитать соответствия",
    "The mapping file must contain a JSON object.":
        "Файл соответствий должен содержать JSON-объект.",
    "the mapping file must contain a JSON object":
        "файл соответствий должен содержать JSON-объект",
    "Cannot save mapping": "Не удалось сохранить соответствия",
    "Cannot export mapping": "Не удалось экспортировать соответствия",
    "Cannot export comparison": "Не удалось экспортировать сравнение",
    "Cannot compare mappings": "Не удалось сравнить соответствия",
    "Mapping exported": "Соответствия экспортированы",
    "Comparison exported": "Сравнение экспортировано",
    "Saved {count} entries to\n{path}": "Сохранено записей: {count}\n{path}",
    "Export mapping as JSON": "Экспортировать соответствия в JSON",
    "Export mapping as CSV": "Экспортировать соответствия в CSV",
    "Export comparison as CSV": "Экспортировать сравнение в CSV",
    "Compare with another mapping": "Сравнить с другим файлом соответствий",
    "Compare:": "Сравнить:",
    # --------------------------------------------------------- mapping window
    "Identifier mapping": "Таблица идентификаторов",
    "Filter": "Фильтр",
    "Export JSON": "Экспорт JSON",
    "Export CSV": "Экспорт CSV",
    "Compare…": "Сравнить…",
    "Copy generated": "Копировать созданное",
    "Close": "Закрыть",
    "Kind": "Тип",
    "Namespace": "Пространство имён",
    "Original": "Оригинал",
    "Generated": "Создано",
    "Before": "До",
    "After": "После",
    "{rows} of {total} identifier(s)": "{rows} из {total} идентификатор(ов)",
    "{total} identifier(s)": "{total} идентификатор(ов)",
    # --------------------------------------------------------- compare window
    "Mapping comparison": "Сравнение соответствий",
    "Only changes": "Только изменения",
    "added": "добавлено",
    "removed": "удалено",
    "changed": "изменено",
    "same": "без изменений",
    "{added} added · {removed} removed · {changed} changed · {same} unchanged":
        "добавлено: {added} · удалено: {removed} · изменено: {changed} · без изменений: {same}",
    "seeds differ": "сиды различаются",
    "Compare with previous build": "Сравнить с предыдущей сборкой",
    "This build has no mapping file.": "У этой сборки нет файла соответствий.",
    "The previous build has no mapping file.":
        "У предыдущей сборки нет файла соответствий.",
    "There is no previous build with a mapping file.":
        "Нет предыдущей сборки с файлом соответствий.",
    # ------------------------------------------------------------ build flow
    "Build: {language} | mode={mode} | passes={passes}":
        "Сборка: {language} | режим={mode} | проходы={passes}",
    "Dry run: {language} | mode={mode} | passes={passes}":
        "Пробный запуск: {language} | режим={mode} | проходы={passes}",
    "Finished with {count} file error(s).":
        "Завершено с ошибками в файлах: {count}.",
    "Done: {count} file(s); seed {seed}.":
        "Готово: файлов — {count}; сид — {seed}.",
    "Dry run: no files were written.": "Пробный запуск: файлы не записывались.",
    "Output: {output}; mapping: {mapping}.":
        "Результат: {output}; соответствия: {mapping}.",
    "Build complete: {count} file(s).": "Сборка завершена: файлов — {count}.",
    "Dry run complete: {count} file(s).":
        "Пробный запуск завершён: файлов — {count}.",
    "{count} file(s) failed. See the log for details.":
        "Файлов с ошибками: {count}. Подробности в журнале.",
    "Build finished with errors": "Сборка завершена с ошибками",
    "See the log for details.": "Подробности в журнале.",
    # ------------------------------------------------------------ language info
    "Unknown language {language}.": "Неизвестный язык {language}.",
    "{display}: not supported — {reason}":
        "{display}: не поддерживается — {reason}",
    "no backend": "нет бэкенда",
    "C# (Roslyn source / Cecil assembly renamer)":
        "C# (исходники Roslyn / переименование сборок Cecil)",
    "Python (CPython AST)": "Python (AST CPython)",
    "JavaScript/TypeScript (Babel bridge)": "JavaScript/TypeScript (мост Babel)",
    "Java bytecode (class-file renamer)":
        "Java-байткод (переименование class-файлов)",
    "{display} — extensions {extensions}; passes: {passes}":
        "{display} — расширения {extensions}; проходы: {passes}",
    # ------------------------------------------------------------- mode help
    "Library-safe": "Библиотечный (безопасный)",
    "Renames locals and encrypts strings. Keeps the public module surface, class members, and dynamic-name modules intact.":
        "Переименовывает локальные имена и шифрует строки. Сохраняет публичную "
        "поверхность модуля, члены классов и модули с динамическими именами.",
    "Lowest compatibility risk. Not intended to resist a determined analyst.":
        "Минимальный риск совместимости. Не рассчитан на сопротивление "
        "целенаправленному аналитику.",
    "Balanced": "Сбалансированный",
    "The default application mode: local renaming, string encryption, and a light layer of opaque predicates.":
        "Режим приложения по умолчанию: локальное переименование, шифрование строк "
        "и лёгкий слой непрозрачных предикатов.",
    "Module-level functions/classes keep their names, so external imports remain valid.":
        "Функции и классы уровня модуля сохраняют имена, поэтому внешние импорты "
        "продолжают работать.",
    "Aggressive": "Агрессивный",
    "Renames module symbols too, adds control-flow flattening, and increases opaque predicates.":
        "Переименовывает и символы модуля, добавляет выравнивание потока управления "
        "и усиливает непрозрачные предикаты.",
    "Best for a closed, fully bundled application.  Directory inputs rewrite exact in-tree imports; dynamic imports still require a manual review.":
        "Лучше всего для закрытого, полностью собранного приложения. Для каталогов "
        "точные импорты внутри дерева переписываются; динамические импорты всё ещё "
        "требуют ручной проверки.",
    "Maximum (closed world)": "Максимальный (закрытый мир)",
    "Everything enabled, including module variables. Use only when the whole program is obfuscated together.":
        "Включено всё, включая переменные модуля. Используйте, только когда вся "
        "программа обфусцируется вместе.",
    "High risk: can break imports, reflection, pickling, globals(), and external integrations. Requires a closed-world build.":
        "Высокий риск: может нарушить импорты, рефлексию, pickling, globals() и "
        "внешние интеграции. Требуется сборка в закрытом мире.",
    "Risk: {risk}": "Риск: {risk}",
    # --------------------------------------------------------------- misc UI
    "Apply to all files": "Применить ко всем файлам",
    # ------------------------------------------------------------------- CLI
    "Modular, multi-language source obfuscation pipeline":
        "Модульный конвейер обфускации исходников для разных языков",
    "run an obfuscation build": "запустить сборку обфускации",
    "TOML config path": "путь к TOML-конфигурации",
    "force an obfuscation preset instead of the config's mode":
        "принудительно выбрать пресет вместо режима из конфигурации",
    "override the master seed": "переопределить мастер-сид",
    "override the mapping output path":
        "переопределить путь файла соответствий",
    "parse and transform only": "только разобрать и преобразовать",
    "refuse to replace existing output files":
        "не перезаписывать существующие файлы результата",
    "continue after a per-file error and report all failures":
        "продолжать после ошибки файла и сообщить обо всех ошибках",
    "comma-separated pass override, e.g. rename,strings,opaque":
        "проходы через запятую, например rename,strings,opaque",
    "list language plugins": "показать языковые плагины",
    "list obfuscation presets": "показать пресеты обфускации",
    "launch the desktop GUI": "запустить настольный GUI",
    "print environment diagnostics and exit":
        "показать диагностику окружения и выйти",
    "interface language": "язык интерфейса",
    "increase verbosity (repeat for debug)":
        "увеличить подробность (повторите для отладки)",
    "show this help message and exit": "показать эту справку и выйти",
    "show program's version number and exit":
        "показать версию программы и выйти",
    "usage:": "использование:",
    "positional arguments:": "позиционные аргументы:",
    "optional arguments:": "необязательные аргументы:",
    "options:": "параметры:",
    "passes:": "проходы:",
    "risk:": "риск:",
    "extensions:": "расширения:",
    "reason:": "причина:",
    "mode:": "режим:",
    "seed:": "сид:",
    "mapping:": "соответствия:",
    "files:": "файлы:",
    "errors:": "ошибки:",
    "dry run: no files written": "пробный запуск: файлы не записаны",
    "<custom>": "<свои>",
    "<in-memory>": "<в памяти>",
    "unsupported": "не поддерживается",
    # ---------------------------------------------------------------- doctor
    "Proteus environment": "Окружение Proteus",
    "Python:": "Python:",
    "Platform:": "Платформа:",
    "Tkinter:": "Tkinter:",
    "Node.js:": "Node.js:",
    "Babel bridge:": "Мост Babel:",
    "dotnet:": "dotnet:",
    "C# tool:": "Инструмент C#:",
    "Java runtime:": "Java runtime:",
    "Java compiler:": "Компилятор Java:",
    "not found": "не найден",
    "not built": "не собран",
    "not available": "недоступен",
    "available": "доступен",
    "Language plugins": "Языковые плагины",
    "language 'javascript' is not supported: Node.js is not installed or is not on PATH":
        "язык 'javascript' не поддерживается: Node.js не установлен или отсутствует в PATH",
    "language 'javascript' is not supported: the Babel bridge or its node_modules is missing; run 'npm install' in the bridge directory or set PROTEUS_BABEL_BRIDGE":
        "язык 'javascript' не поддерживается: мост Babel или его node_modules отсутствуют; "
        "выполните 'npm install' в каталоге bridge или задайте PROTEUS_BABEL_BRIDGE",
    "language 'csharp' is not supported: the .NET runtime is not installed or 'dotnet' is not on PATH":
        "язык 'csharp' не поддерживается: .NET runtime не установлен или 'dotnet' отсутствует в PATH",
    "language 'csharp' is not supported: the C# tool is missing; set PROTEUS_CSHARP_TOOL or install the .NET SDK":
        "язык 'csharp' не поддерживается: инструмент C# отсутствует; задайте "
        "PROTEUS_CSHARP_TOOL или установите .NET SDK",
    # ------------------------------------------------------- pipeline messages
    "language=%s files=%d seed=%s passes=%s":
        "язык=%s файлов=%d сид=%s проходы=%s",
    "wrote %s": "записано %s",
    "validated %s (dry run)": "проверено %s (пробный запуск)",
    "wrote runtime file %s": "записан служебный файл %s",
    "saved mapping to %s": "соответствия сохранены в %s",
    "running validation command: %s": "запуск команды проверки: %s",
    "plugin cleanup failed": "ошибка очистки плагина",
    # ------------------------------------------------------------ CLI errors
    "--passes must contain at least one pass":
        "параметр --passes должен содержать хотя бы один проход",
    "unknown command {command!r}": "неизвестная команда {command!r}",
    "the GUI needs Tkinter: {error}": "для GUI требуется Tkinter: {error}",
    "cannot start the GUI: {error}": "не удалось запустить GUI: {error}",
    "Proteus GUI needs a graphical display and a Tk-enabled Python: {error}":
        "Proteus GUI требует графический дисплей и Python с Tk: {error}",
    # ------------------------------------------------------ argparse messages
    "the following arguments are required: ":
        "обязательные аргументы не указаны: ",
    "unrecognized arguments: ": "нераспознанные аргументы: ",
    "invalid choice: ": "недопустимое значение: ",
    "(choose from ": "(допустимо: ",
    "expected one argument": "ожидается один аргумент",
    "ambiguous option: ": "неоднозначный параметр: ",
    " could match ": " возможные варианты: ",
    "argument ": "аргумент ",
    "error: ": "ошибка: ",
}


def _reverse() -> dict[str, str]:
    # Static entries only; template strings contain braces and never appear as
    # literal widget labels.
    return {
        russian: english
        for english, russian in _RU.items()
        if "{" not in english and "{" not in russian
    }


_REVERSE = _reverse()


def get_language() -> str:
    return _current


def set_language(code: str) -> str:
    """Select the active UI language, falling back to English."""

    global _current
    _current = code if code in LANGUAGES else "en"
    return _current


def tr(text: str, **values: Any) -> str:
    """Translate ``text`` and format ``values`` when supplied.

    ``text`` is the English source string.  Missing keys fall back to English,
    which keeps the catalog safely additive.
    """

    template = _RU.get(text, text) if _current == "ru" else text
    if not values:
        return template
    try:
        return template.format(**values)
    except (KeyError, IndexError):
        # A malformed catalog entry must never break a build dialog.
        return text.format(**values)


def _translate_text(text: str) -> str:
    if not text:
        return text
    if _current == "ru":
        return _RU.get(text, text)
    return _REVERSE.get(text, text)


def translate_widgets(root: Any) -> None:
    """Translate static text in an existing Tk widget tree in place."""

    _translate_tree(root)


def _translate_tree(widget: Any) -> None:
    try:
        widget_class = widget.winfo_class()
    except Exception:  # pragma: no cover - destroyed/non-Tk objects
        return

    try:
        current = widget.cget("text")
    except Exception:
        current = None
    if isinstance(current, str) and current:
        try:
            textvariable = widget.cget("textvariable")
        except Exception:
            textvariable = ""
        if not textvariable:
            translated = _translate_text(current)
            if translated != current:
                try:
                    widget.configure(text=translated)
                except Exception:
                    pass

    if widget_class in ("TNotebook", "Notebook"):
        try:
            for tab in widget.tabs():
                current = widget.tab(tab, "text")
                translated = _translate_text(current)
                if translated != current:
                    widget.tab(tab, text=translated)
        except Exception:
            pass

    if widget_class in ("Treeview", "TTreeview"):
        try:
            for column in widget["columns"]:
                current = widget.heading(column, "text")
                translated = _translate_text(current)
                if translated != current:
                    widget.heading(column, text=translated)
        except Exception:
            pass

    try:
        children = widget.winfo_children()
    except Exception:
        return
    for child in children:
        _translate_tree(child)
