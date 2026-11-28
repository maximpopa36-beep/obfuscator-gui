# 🖥️ Efrix GUI — Tauri v2

Настольный GUI обфускатора **Efrix** на **Tauri v2 + Rust + React + TypeScript + Tailwind CSS**.
Это отдельное приложение в `tauri-gui/`; существующий Python/Tkinter GUI
(`src/proteus/gui.py`) не изменяется и продолжает работать через `proteus gui`.

> ⭐ **Понравился Efrix? Поставьте звезду [основному репозиторию](https://github.com/maximpopa36-beep/obfuscator-gui) — это лучшая поддержка проекта!** 🚀

Rust-бэкенд не реализует обфускацию. Он запускает внешний CLI через
`std::process::Command`, передаёт ему аргументы и транслирует `stdout`/`stderr`
во фронтенд через Tauri events. Вся логика обфускации остаётся в Python-ядре.

---

## 1. Интерфейс

Перенесены все перечисленные элементы:

| Элемент | Где находится |
| --- | --- |
| **Start / Stop** | нижняя часть левой панели |
| Язык интерфейса | переключатель **EN / RU** в правом верхнем углу |
| Выбор входного файла/папки | поле `Input file or directory` + `Choose file…` / `Choose folder…` |
| Выбор выходной папки | поле `Output directory` + кнопка с иконкой папки |
| Настройки | кнопка с шестерёнкой в заголовке панели → модальное окно |
| Целевой язык | селектор `Target language` |
| Чекбоксы плагинов | блок `Obfuscation plugins` (rename / strings / opaque / flatten) |
| Уровень агрессивности | слайдер `Aggressiveness` (Safe → Maximum) |
| Индикатор прогресса | полоса под заголовком, статус в правом верхнем углу |
| Логи в реальном времени | тёмная панель `Log` |
| Списки входных/выходных файлов | две таблицы `Input files` / `Output files` |

Для Java и C# доступен только проход `rename`, потому что так объявлены
capabilities соответствующих плагинов. Неподдерживаемые чекбоксы блокируются.

Слайдер задаёт пресет (`safe`, `balanced`, `aggressive`, `maximum`), а
включённые чекбоксы передаются в TOML как явный список `passes` и имеют
приоритет над проходами пресета.

Переключатель **EN / RU** переводит все подписи, статусы, кнопки, таблицы,
модальное окно настроек и сообщения в логе. Выбор сохраняется в
`localStorage` (`efrix.tauri.language.v1`); при первом запуске язык берётся из
системных настроек. Вывод самого CLI не переводится — для него можно добавить
`--lang ru` в **Settings → Extra CLI arguments**.

---

## 2. Структура

```text
tauri-gui/
├── package.json
├── vite.config.ts
├── tsconfig.json
├── index.html
├── assets/
│   └── icon.png
├── src/
│   ├── main.tsx
│   ├── App.tsx
│   ├── styles.css
│   ├── types.ts
│   ├── lib/
│   │   ├── ipc.ts              # invoke/listen-обёртки
│   │   ├── i18n.tsx            # словари EN/RU и провайдер языка
│   │   └── config.ts           # форма -> TOML, разбор extra args
│   └── components/
│       ├── Header.tsx
│       ├── Sidebar.tsx
│       ├── ProgressBar.tsx
│       ├── FilePanel.tsx
│       ├── LogPanel.tsx
│       ├── SettingsDialog.tsx
│       └── Icons.tsx
└── src-tauri/
    ├── Cargo.toml
    ├── build.rs
    ├── tauri.conf.json
    ├── capabilities/
    │   └── default.json
    ├── icons/
    └── src/
        └── main.rs             # команды и стриминг процессов
```

---

## 3. Требования

* Node.js 20+ и npm.
* Rust 1.90+ с toolchain `x86_64-pc-windows-msvc`.
* **Visual Studio Build Tools** с компонентами MSVC и Windows SDK.
* WebView2 Runtime (в Windows 11 уже установлен).

Проверка окружения:

```powershell
npx tauri info
```

Если строка `Couldn't detect any Visual Studio or VS Build Tools instance`
помечена крестиком, Rust-часть собрать нельзя. Установите
[Build Tools for Visual Studio](https://aka.ms/vs/17/release/vs_BuildTools.exe)
с workload **Desktop development with C++**.

---

## 4. Запуск

```powershell
cd tauri-gui
npm install
npm run tauri:dev
```

Сборка установщика:

```powershell
npm run tauri:build
```

Только фронтенд (без IPC, для проверки вёрстки):

```powershell
npm run dev
```

В обычном браузере Tauri API недоступно, поэтому приложение покажет
предупреждение в логе. Для реальной работы нужно окно Tauri.

CLI ищется автоматически в таком порядке:

1. переменная окружения `EFRIX_CLI` (поддерживается и старая `PROTEUS_CLI`);
2. `EfrixCLI` или `ProteusCLI` рядом с приложением или в ближайшем каталоге `dist/`;
3. `proteus` в `PATH`.

При разработке из этого репозитория находится `../dist/ProteusCLI.exe`.
Путь можно изменить в **Настройки → Исполняемый файл CLI**.

---

## 5. IPC-контракт

### Команды

| Команда | Аргументы | Результат |
| --- | --- | --- |
| `start_obfuscation` | `{ request: StartRequest }` | `void` |
| `stop_obfuscation` | `{ runId }` | `boolean` |
| `list_files` | `{ path, recursive? }` | `FileEntry[]` |
| `save_build_config` | `{ runId, contents }` | абсолютный путь к TOML |
| `default_cli_path` | — | `string \| null` |

```ts
interface StartRequest {
  runId: string;
  program: string;
  args: string[];
  cwd?: string | null;
  env?: Record<string, string>;
}
```

### События

| Событие | Payload |
| --- | --- |
| `obfuscator-log` | `{ runId, stream: "stdout" \| "stderr", line }` |
| `obfuscator-exit` | `{ runId, code: number \| null, success: boolean }` |
| `obfuscator-progress` | `{ runId, current, total }` |

### Пример invoke-вызова

```ts
import { invoke } from "@tauri-apps/api/core";

const runId = crypto.randomUUID();

await invoke("start_obfuscation", {
  request: {
    runId,
    program: "C:\\efrix\\dist\\ProteusCLI.exe",
    args: ["obfuscate", "-c", "C:\\Temp\\efrix-build.toml"],
    cwd: "C:\\efrix",
    env: {},
  },
});
```

Подписка на лог:

```ts
import { listen } from "@tauri-apps/api/event";

const unlisten = await listen("obfuscator-log", (event) => {
  const { runId, stream, line } = event.payload as {
    runId: string;
    stream: "stdout" | "stderr";
    line: string;
  };
  console.log(`[${runId}/${stream}] ${line}`);
});
```

---

## 6. Как форма превращается в вызов CLI

Фронтенд сам собирает TOML, потому что схема конфигурации принадлежит
Python-ядру, а Rust-бэкенд должен оставаться универсальным адаптером процессов.
Файл пишется командой `save_build_config` в кэш приложения:

```text
%LOCALAPPDATA%\com.efrix.obfuscator\builds\<run-id>.toml
```

Пример содержимого:

```toml
[project]
input = "C:/projects/app/src"
output = "C:/projects/app/build"
language = "python"
mode = "balanced"
passes = ["rename", "strings", "opaque"]
overwrite = true
fail_fast = true

[project.validation]
compile = true
timeout = 120
```

Затем вызывается:

```text
ProteusCLI.exe obfuscate -c <config.toml> [extra args]
```

Дополнительные аргументы из **Настройки → Дополнительные аргументы CLI** добавляются в
конец. Кавычки группируют один аргумент, например
`--seed "my seed"`.

### Прогресс

Если CLI печатает в `stdout` строку вида:

```text
PROTEUS_PROGRESS 3 12
```

бэкенд не показывает её в логе, а отправляет событие `obfuscator-progress`.
Без таких строк интерфейс показывает неопределённый прогресс, пока процесс
запущен. Текущий Python CLI этих маркеров пока не печатает; контракт добавлен,
чтобы прогресс можно было включить без изменения Rust-кода.

---

## 7. Что сознательно не реализовано

* Разбор Python/JavaScript/Java/C# и сами преобразования — это делает
  существующее Python-ядро.
* Генерация mapping, validation и запись результата — тоже ядро.
* Rust не знает о TOML-схеме CLI и не пытается командовать плагинами.
* Python/Tkinter GUI не удалён и не переписан.

---

## 8. Диагностика

**`link.exe not found` / `cargo check` падает на build script**

Установите Visual Studio Build Tools с MSVC и Windows SDK, затем откройте новый
терминал. Проверка: `npx tauri info`.

**`Tauri bridge is unavailable` в логе**

Окно открыто через `npm run dev` в браузере. Запускайте `npm run tauri:dev`.

**CLI не находится**

Укажите путь в **Настройки → Исполняемый файл CLI**. Для этого репозитория это
`dist/ProteusCLI.exe` (от корня проекта) или `../dist/ProteusCLI.exe` из
`tauri-gui/`.

**Кириллица в логах**

Python CLI переключает консоль на UTF-8 при `--lang ru`. Чтобы включить русский
в этом GUI, добавьте `--lang ru` в **Extra CLI arguments**.
