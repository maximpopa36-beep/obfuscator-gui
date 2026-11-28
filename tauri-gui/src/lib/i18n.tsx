import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import type { ReactNode } from "react";

export type UiLanguage = "en" | "ru";

const STORAGE_KEY = "efrix.tauri.language.v1";

const en = {
  "header.subtitle": "source obfuscation pipeline",
  "language.label": "Interface language",

  "status.idle": "Idle",
  "status.running": "Running",
  "status.stopping": "Stopping…",
  "status.completed": "Completed",
  "status.failed": "Failed",
  "status.stopped": "Stopped",

  "sidebar.title": "Build configuration",
  "sidebar.subtitle": "External CLI adapter · no obfuscation in Rust",
  "sidebar.settings": "Settings",
  "sidebar.openSettings": "Open settings",

  "input.title": "Input file or directory",
  "input.placeholder": "C:\\path\\to\\source",
  "input.aria": "Input file or directory",
  "input.file": "Choose file…",
  "input.folder": "Choose folder…",

  "output.title": "Output directory",
  "output.placeholder": "C:\\path\\to\\output",
  "output.aria": "Output directory",
  "output.choose": "Choose output folder",

  "target.title": "Target language",
  "target.aria": "Target language",
  "language.python": "Python",
  "language.javascript": "JavaScript / TypeScript",
  "language.java": "Java bytecode",
  "language.csharp": "C#",

  "plugins.title": "Obfuscation plugins",
  "plugins.unavailable": "Unavailable",
  "plugins.unavailableFor": "{plugin} is not available for {language}",

  "pass.rename.label": "Rename identifiers",
  "pass.rename.detail": "Locals and parameters",
  "pass.strings.label": "Encrypt strings",
  "pass.strings.detail": "Chunked payloads",
  "pass.opaque.label": "Opaque predicates",
  "pass.opaque.detail": "Always-true branches",
  "pass.flatten.label": "Flatten control flow",
  "pass.flatten.detail": "Dispatcher blocks",

  "aggressiveness.title": "Aggressiveness",
  "aggressiveness.aria": "Aggressiveness",
  "aggressiveness.presetPrefix": "Preset",
  "aggressiveness.presetSuffix": ". Checked plugins override its passes.",
  "mode.safe": "Safe",
  "mode.balanced": "Balanced",
  "mode.aggressive": "Aggressive",
  "mode.maximum": "Maximum",
  "modeLegend.safe": "Safe",
  "modeLegend.balanced": "Balanced",
  "modeLegend.aggressive": "Aggressive",
  "modeLegend.maximum": "Maximum",

  "actions.start": "Start",
  "actions.stop": "Stop",

  "progress.idle": "Ready to build",
  "progress.running": "Obfuscating",
  "progress.stopping": "Stopping the CLI process…",
  "progress.completed": "Build completed",
  "progress.failed": "Build failed",
  "progress.stopped": "Build stopped",
  "progress.waiting": "Waiting for the CLI…",
  "progress.written": "All files written",
  "progress.none": "No active build",
  "progress.aria": "Build progress",
  "progress.indeterminate": "Build in progress",
  "progress.percent": "Build {percent}%",

  "files.inputTitle": "Input files",
  "files.outputTitle": "Output files",
  "files.name": "Name",
  "files.relativePath": "Relative path",
  "files.size": "Size",
  "files.reading": "Reading files…",
  "files.emptyInput": "Choose an input file or directory to list the source files.",
  "files.emptyOutput": "Choose an output directory to list the generated files.",
  "files.noneInput": "No files found in this location.",
  "files.noneOutput": "No generated files yet.",

  "log.title": "Log",
  "log.live": "Live",
  "log.idle": "Idle",
  "log.empty": "Log output will appear here when a build starts.",
  "log.aria": "Build log",

  "settings.title": "Settings",
  "settings.subtitle": "Connection between the GUI and the external CLI.",
  "settings.close": "Close settings",
  "settings.program": "CLI executable",
  "settings.programPlaceholder": "C:\\path\\to\\cli.exe",
  "settings.browse": "Browse…",
  "settings.programHintA": "Defaults to the CLI next to the app or in",
  "settings.programHintB": "when one is found.",
  "settings.cwd": "Working directory",
  "settings.cwdPlaceholder": "Optional — the CLI inherits the app directory",
  "settings.chooseCwd": "Choose working directory",
  "settings.args": "Extra CLI arguments",
  "settings.argsPlaceholder": "Optional — e.g. --keep-going --seed \"my seed\"",
  "settings.argsHintA": "Appended after",
  "settings.argsHintB": "Quotes group one argument.",
  "settings.info": "The GUI writes a TOML config to the app cache and runs the selected executable. Rust only spawns the process and streams its output; it never implements obfuscation itself.",
  "settings.cancel": "Cancel",
  "settings.save": "Save settings",
  "settings.requiredProgram": "Set the CLI executable before starting a build.",

  "dialog.selectProgram": "Select the CLI executable",
  "dialog.selectCwd": "Select the working directory",
  "dialog.selectInputFile": "Select an input file",
  "dialog.selectInputDir": "Select an input directory",
  "dialog.selectOutputDir": "Select an output directory",
  "dialog.allFiles": "All files",

  "app.bridgeWarning": "Tauri bridge is unavailable. Open the window with `npm run tauri:dev` instead of a plain browser.",
  "app.subscribeError": "Cannot subscribe to backend events: {message}",
  "app.exitCode": "CLI process exited with code {code}.",
  "app.failed": "The CLI process failed. See the log for details.",
  "app.preparing": "Preparing the build configuration…",
  "app.configWritten": "Configuration written to {path}",
  "app.starting": "Starting {command}",
  "app.stopping": "Stopping the CLI process…",
  "app.alreadyExited": "The CLI process had already exited.",
  "app.settingsSaved": "Settings saved.",
  "app.errInput": "Choose an input file or directory.",
  "app.errOutput": "Choose an output directory.",
  "app.errSame": "Input and output must differ.",
  "app.errNoPlugins": "Enable at least one obfuscation plugin.",
  "app.errNoProgram": "Set the CLI executable in Settings.",
} as const;

export type MessageKey = keyof typeof en;

const ru = {
  "header.subtitle": "конвейер обфускации исходников",
  "language.label": "Язык интерфейса",

  "status.idle": "Ожидание",
  "status.running": "Работает",
  "status.stopping": "Остановка…",
  "status.completed": "Готово",
  "status.failed": "Ошибка",
  "status.stopped": "Остановлено",

  "sidebar.title": "Конфигурация сборки",
  "sidebar.subtitle": "Адаптер внешнего CLI · без обфускации в Rust",
  "sidebar.settings": "Настройки",
  "sidebar.openSettings": "Открыть настройки",

  "input.title": "Входной файл или папка",
  "input.placeholder": "C:\\path\\to\\source",
  "input.aria": "Входной файл или папка",
  "input.file": "Выбрать файл…",
  "input.folder": "Выбрать папку…",

  "output.title": "Выходная папка",
  "output.placeholder": "C:\\path\\to\\output",
  "output.aria": "Выходная папка",
  "output.choose": "Выбрать выходную папку",

  "target.title": "Целевой язык",
  "target.aria": "Целевой язык",
  "language.python": "Python",
  "language.javascript": "JavaScript / TypeScript",
  "language.java": "Java (байткод)",
  "language.csharp": "C#",

  "plugins.title": "Плагины обфускации",
  "plugins.unavailable": "Недоступно",
  "plugins.unavailableFor": "{plugin} недоступен для {language}",

  "pass.rename.label": "Переименование",
  "pass.rename.detail": "Локальные и параметры",
  "pass.strings.label": "Шифрование строк",
  "pass.strings.detail": "Блочные данные",
  "pass.opaque.label": "Непрозрачные предикаты",
  "pass.opaque.detail": "Всегда истинные ветки",
  "pass.flatten.label": "Сплющивание потока",
  "pass.flatten.detail": "Блоки диспетчера",

  "aggressiveness.title": "Агрессивность",
  "aggressiveness.aria": "Агрессивность",
  "aggressiveness.presetPrefix": "Режим:",
  "aggressiveness.presetSuffix": ". Отмеченные плагины переопределяют его проходы.",
  "mode.safe": "Безопасный",
  "mode.balanced": "Сбалансированный",
  "mode.aggressive": "Агрессивный",
  "mode.maximum": "Максимальный",
  "modeLegend.safe": "Безопасно",
  "modeLegend.balanced": "Баланс",
  "modeLegend.aggressive": "Агрессивно",
  "modeLegend.maximum": "Максимум",

  "actions.start": "Запуск",
  "actions.stop": "Остановить",

  "progress.idle": "Готово к сборке",
  "progress.running": "Идёт обфускация",
  "progress.stopping": "Остановка процесса CLI…",
  "progress.completed": "Сборка завершена",
  "progress.failed": "Сборка не удалась",
  "progress.stopped": "Сборка остановлена",
  "progress.waiting": "Ожидание CLI…",
  "progress.written": "Все файлы записаны",
  "progress.none": "Нет активной сборки",
  "progress.aria": "Прогресс сборки",
  "progress.indeterminate": "Сборка выполняется",
  "progress.percent": "Сборка {percent}%",

  "files.inputTitle": "Входные файлы",
  "files.outputTitle": "Выходные файлы",
  "files.name": "Имя",
  "files.relativePath": "Относительный путь",
  "files.size": "Размер",
  "files.reading": "Чтение файлов…",
  "files.emptyInput": "Выберите входной файл или папку, чтобы увидеть исходные файлы.",
  "files.emptyOutput": "Выберите выходную папку, чтобы увидеть созданные файлы.",
  "files.noneInput": "В этом месте файлов не найдено.",
  "files.noneOutput": "Созданных файлов пока нет.",

  "log.title": "Лог",
  "log.live": "В работе",
  "log.idle": "Ожидание",
  "log.empty": "Здесь появятся записи после запуска сборки.",
  "log.aria": "Лог сборки",

  "settings.title": "Настройки",
  "settings.subtitle": "Подключение GUI к внешнему CLI.",
  "settings.close": "Закрыть настройки",
  "settings.program": "Исполняемый файл CLI",
  "settings.programPlaceholder": "C:\\path\\to\\cli.exe",
  "settings.browse": "Обзор…",
  "settings.programHintA": "По умолчанию используется CLI рядом с приложением или в",
  "settings.programHintB": "если он найден.",
  "settings.cwd": "Рабочая папка",
  "settings.cwdPlaceholder": "Необязательно — CLI наследует папку приложения",
  "settings.chooseCwd": "Выбрать рабочую папку",
  "settings.args": "Дополнительные аргументы CLI",
  "settings.argsPlaceholder": "Необязательно — например, --keep-going --seed \"my seed\"",
  "settings.argsHintA": "Добавляются после",
  "settings.argsHintB": "Кавычки объединяют один аргумент.",
  "settings.info": "GUI записывает TOML-конфигурацию в кэш приложения и запускает выбранный файл. Rust только запускает процесс и передаёт его вывод — обфускацию он не выполняет.",
  "settings.cancel": "Отмена",
  "settings.save": "Сохранить",
  "settings.requiredProgram": "Укажите исполняемый файл CLI перед запуском сборки.",

  "dialog.selectProgram": "Выберите исполняемый файл CLI",
  "dialog.selectCwd": "Выберите рабочую папку",
  "dialog.selectInputFile": "Выберите входной файл",
  "dialog.selectInputDir": "Выберите входную папку",
  "dialog.selectOutputDir": "Выберите выходную папку",
  "dialog.allFiles": "Все файлы",

  "app.bridgeWarning": "Мост Tauri недоступен. Откройте окно через `npm run tauri:dev`, а не в обычном браузере.",
  "app.subscribeError": "Не удалось подписаться на события бэкенда: {message}",
  "app.exitCode": "Процесс CLI завершился с кодом {code}.",
  "app.failed": "Процесс CLI завершился с ошибкой. Подробности в логе.",
  "app.preparing": "Подготовка конфигурации сборки…",
  "app.configWritten": "Конфигурация записана в {path}",
  "app.starting": "Запуск {command}",
  "app.stopping": "Остановка процесса CLI…",
  "app.alreadyExited": "Процесс CLI уже завершился.",
  "app.settingsSaved": "Настройки сохранены.",
  "app.errInput": "Выберите входной файл или папку.",
  "app.errOutput": "Выберите выходную папку.",
  "app.errSame": "Входная и выходная папки должны различаться.",
  "app.errNoPlugins": "Включите хотя бы один плагин обфускации.",
  "app.errNoProgram": "Укажите исполняемый файл CLI в настройках.",
} satisfies Record<MessageKey, string>;

const messages: Record<UiLanguage, Record<MessageKey, string>> = { en, ru };

type Interpolation = Record<string, string | number>;

function interpolate(template: string, vars?: Interpolation): string {
  if (!vars) return template;
  return template.replace(/\{(\w+)\}/g, (match, name) =>
    name in vars ? String(vars[name]) : match,
  );
}

export type Translate = (key: MessageKey, vars?: Interpolation) => string;

function loadLanguage(): UiLanguage {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY);
    if (saved === "en" || saved === "ru") return saved;
  } catch {
    // Storage may be blocked; fall through to the system language.
  }
  if (
    typeof navigator !== "undefined" &&
    navigator.language.toLowerCase().startsWith("ru")
  ) {
    return "ru";
  }
  return "en";
}

interface I18nValue {
  lang: UiLanguage;
  setLang: (language: UiLanguage) => void;
  t: Translate;
}

const I18nContext = createContext<I18nValue | null>(null);

export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<UiLanguage>(loadLanguage);

  const setLang = useCallback((next: UiLanguage) => {
    setLangState(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // The choice still applies for the current session.
    }
  }, []);

  const t = useCallback<Translate>(
    (key, vars) => interpolate(messages[lang][key] ?? messages.en[key], vars),
    [lang],
  );

  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);

  const value = useMemo(() => ({ lang, setLang, t }), [lang, setLang, t]);

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nValue {
  const value = useContext(I18nContext);
  if (!value) {
    throw new Error("useI18n must be used inside I18nProvider");
  }
  return value;
}

function ruPlural(
  count: number,
  one: string,
  few: string,
  many: string,
): string {
  const mod10 = count % 10;
  const mod100 = count % 100;
  if (mod10 === 1 && mod100 !== 11) return one;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few;
  return many;
}

export function fileCountText(
  lang: UiLanguage,
  current: number,
  total: number,
): string {
  if (lang === "ru") {
    return `${current} / ${total} ${ruPlural(total, "файл", "файла", "файлов")}`;
  }
  return `${current} / ${total} ${total === 1 ? "file" : "files"}`;
}

export function lineCountText(lang: UiLanguage, count: number): string {
  if (lang === "ru") {
    return `${count} ${ruPlural(count, "строка", "строки", "строк")}`;
  }
  return `${count} ${count === 1 ? "line" : "lines"}`;
}
