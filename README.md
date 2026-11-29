# 🧬 Proteus

**English** | [Русский](README.ru.md)

**⚙️ Modular, multi-language source obfuscation pipeline.**

> ⭐ **If this project is useful to you, please give it a star — it helps others
> find the repo and keeps development going!** 🚀

> 🚀 **Just want to run it?** Grab the Windows installer from the
> [Releases page](https://github.com/maximpopa36-beep/obfuscator-gui/releases/latest)
> — it installs Efrix and creates desktop and Start Menu shortcuts.  Prefer a
> portable copy? Download the repo and launch `Efrix.lnk` (or `Efrix/Efrix.exe`).

Proteus is an open-source reference implementation of the *single core + language
plugins* architecture.  The core never tries to parse every language with one
grammar.  It owns configuration, deterministic seeds, identifier mappings, file
discovery, the `parse -> transform -> emit` lifecycle, validation, and atomic
output.  Each language plugin owns its parser, intermediate representation,
transforms, printer, and syntax validation.

> **Status: alpha / educational.**  The Python, JavaScript, Java bytecode, and
> C# plugins are functional and tested.  Four obfuscation presets, a Tkinter
> desktop GUI, and standalone Windows/macOS/Linux executables ship with the core.
> Java operates on compiled `.class`/`.jar` files; C# uses a Roslyn bridge built
> from the .NET SDK.  Obfuscation raises the cost of reverse engineering; it is
> not encryption and does not protect secrets shipped inside a client.

---

## 1. Architecture

```text
proteus/
├── pyproject.toml
├── configs/
│   └── python.toml                 # example build
├── examples/python/input/app.py
├── bridge/                         # external backends
│   ├── obfuscate.js                # JSON bridge + long-lived --server mode
│   ├── package.json
│   ├── package-lock.json
│   └── csharp/                     # Roslyn source + Mono.Cecil assembly renamer
├── packaging/
│   ├── build.py                    # cross-platform release driver
│   ├── gui_entry.py                # PyInstaller entry point
│   ├── cli_entry.py
│   ├── bundle_node.py              # copy Node.js into packaging/vendor
│   ├── Proteus.spec                # windowed GUI executable
│   └── ProteusCLI.spec             # console CLI executable
├── .github/workflows/build.yml     # Windows/macOS/Linux build matrix
├── src/proteus/
│   ├── cli.py                      # obfuscate / plugins / modes / gui
│   ├── gui.py                      # Tkinter desktop front-end
│   ├── __main__.py
│   ├── core/
│   │   ├── config.py               # TOML -> typed Config (+ TOML writer)
│   │   ├── context.py              # per-file TransformContext
│   │   ├── errors.py               # typed error hierarchy
│   │   ├── mapping.py              # persistent names + comparison helper
│   │   ├── modes.py                # safe / balanced / aggressive / maximum
│   │   ├── pipeline.py             # discovery + parse/transform/emit + output
│   │   ├── registry.py             # built-ins + entry points
│   │   ├── rng.py                  # HMAC-SHA256 child seeds
│   │   └── types.py                # SourceUnit / EmittedUnit / results
│   └── plugins/
│       ├── base.py                 # Obfuscator ABC + UnsupportedPlugin
│       ├── python/
│       │   ├── plugin.py           # integration with the core
│       │   ├── analysis.py         # lexical scope analysis
│       │   ├── package.py          # cross-file package index + import rewrite
│       │   ├── renamer.py          # scope-aware renaming
│       │   ├── strings.py          # HMAC-SHA256 / XOR + runtime decoder
│       │   ├── opaque.py           # opaque predicate / dead code
│       │   ├── flatten.py          # conservative straight-line flattening
│       │   └── util.py
│       ├── javascript/plugin.py    # Babel bridge integration
│       ├── java/
│       │   ├── plugin.py           # .class/.jar bytecode obfuscator
│       │   └── classfile.py        # constant-pool/attribute parser + writer
│       └── csharp/plugin.py        # persistent Roslyn tool integration
└── tests/
    ├── test_cli.py
    ├── test_core.py
    ├── test_csharp_plugin.py
    ├── test_java_plugin.py
    ├── test_javascript_plugin.py
    ├── test_modes.py
    ├── test_package.py
    ├── test_python_plugin.py
    └── helpers.py
```

### Why not one universal parser?

A universal parser is a trap: Python's indentation and scoping rules, JavaScript
ASI and modules, JVM bytecode, and C# expression trees have incompatible
semantics.  A lowest-common-denominator AST loses exactly the information that
safe transformations need.  Proteus therefore isolates languages at the plugin
boundary and shares only language-neutral concerns.

### Pipeline

```text
config.toml
    |
    v
Config -> Registry -> Obfuscator (language plugin)
                           |
  SourceUnit -> parse -----+-----> plugin IR
                           |
                           +-----> transform(pass 1..N)
                           |
                           +-----> emit -> EmittedUnit
                           |
                           +-----> validate (re-parse / compile)
    |
    v
atomic write + mapping.json + optional validation command
```

Plugins are closed after each build (`Obfuscator.close()`), so subprocess
backends do not leak processes when a build succeeds or fails.

### Determinism

* One master seed is loaded from config or generated with `secrets.token_hex`.
* Every file/pass gets a child stream derived with HMAC-SHA256 of a label, so
  filesystem iteration order cannot change the output.
* The mapping file stores `seed` plus every `original -> generated` decision.
  Re-running with the same mapping and seed is byte-for-byte reproducible.
* The mapping file is the Rosetta Stone for the build.  Keep it out of the
  published artifact and restrict access to it.

### Failure model

* Unknown language -> `UnsupportedLanguageError`.
* Registered but unavailable backend -> `UnsupportedLanguageError` with a reason
  (the `UnsupportedPlugin` helper implements this).
* Pass not implemented by a plugin -> `UnsupportedPassError` before any file is
  written.
* Parse/transform/emit/validation failures -> typed `ProteusError` subclasses.
* `fail_fast = false` reports per-file failures and continues; the mapping is
  still persisted for resumable builds.

---

## 2. Plugin contract

The only interface a language implements is `proteus.plugins.base.Obfuscator`:

```python
class Obfuscator(ABC):
    language: ClassVar[str]
    extensions: ClassVar[tuple[str, ...]]
    capabilities: ClassVar[frozenset[str]]
    display_name: ClassVar[str] = ""

    def check_supported(self) -> None: ...

    @abstractmethod
    def parse(self, unit: SourceUnit, ctx: TransformContext) -> Any: ...

    @abstractmethod
    def transform(self, tree: Any, unit: SourceUnit, ctx: TransformContext) -> Any: ...

    @abstractmethod
    def emit(self, tree: Any, unit: SourceUnit, ctx: TransformContext) -> EmittedUnit: ...

    def validate(self, emitted: EmittedUnit, unit: SourceUnit, ctx: TransformContext) -> None: ...

    def finalize(self, ctx: TransformContext) -> Mapping[str, str]:
        return {}

    def close(self) -> None:
        """Release subprocesses or temporary resources after a build."""
```

Plugins can be discovered in two ways:

1. built-in modules listed in `core/registry.py`;
2. Python package entry points in the `proteus.plugins` group:

```toml
[project.entry-points."proteus.plugins"]
ruby = "proteus_ruby.plugin:RubyObfuscator"
```

A plugin that cannot run must raise `UnsupportedLanguageError` from
`check_supported()`; it must never silently emit the input unchanged.

---

## 3. Quick start

### 3.1 Standalone executables

`dist/Proteus` (`.exe` on Windows) is a self-contained windowed application: it
bundles Tkinter, the JavaScript bridge, and the built-in plugins, so it starts
without a source checkout, an installed package, or `PYTHONPATH`.
`dist/ProteusCLI` exposes the same pipeline as a console program.  The same
specs build on Windows, macOS, and Linux.

```powershell
.\dist\Proteus.exe
.\dist\ProteusCLI.exe plugins
.\dist\ProteusCLI.exe obfuscate -c configs\python.toml
```

Node.js is an external runtime requirement **only for JavaScript/TypeScript
input**.  The executable already contains the bridge and its `node_modules`.
When `packaging/vendor/node/` exists at build time, that runtime is embedded too,
so the GUI and CLI work on a machine without Node.js.  Resolution order is:
`PROTEUS_NODE`, the embedded runtime, a `node` directory beside the executable,
`packaging/vendor/node` in a source checkout, then `PATH`.  Set
`PROTEUS_BABEL_BRIDGE` to a directory containing `obfuscate.js` if you want to
override the bundled bridge.

Java inputs need a JRE only to run the obfuscated `.class`/`.jar`; the plugin
itself is pure Python and needs no JDK at build time (the test suite uses a JDK).
C# needs the .NET SDK to build the Roslyn bridge on first use, or a prebuilt
`Proteus.CSharpObfuscator.dll` supplied through `PROTEUS_CSHARP_TOOL`.

### 3.2 From source

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# POSIX:   source .venv/bin/activate
pip install -e .

proteus plugins
proteus modes
proteus obfuscate -c configs/python.toml
python build/python/app.py
proteus gui
```

Without installation, set `PYTHONPATH=src` (PowerShell: `$env:PYTHONPATH="src"`).

The CLI is English by default so scripts and log parsers stay stable.  Pass
`--lang ru` (before or after the subcommand) or set `PROTEUS_LANG=ru` to switch
help, mode/plugin listings, build summaries, and pipeline log messages to
Russian.  `proteus doctor` prints the Python, Tkinter, Node.js, .NET, and JDK
versions it found, which is the fastest way to diagnose a missing backend:

```bash
proteus doctor
proteus --lang ru modes
PROTEUS_LANG=ru proteus plugins
```

Example config:

```toml
[project]
input = "../examples/python/input"
output = "../build/python"
language = "python"
# A mode is a baseline; explicit passes/options below override it.
mode = "aggressive"
passes = ["flatten", "rename", "opaque", "strings"]
seed = "replace-me-with-a-real-random-seed"
mapping = "../build/python-mapping.json"
overwrite = true

[project.validation]
compile = true
command = "python app.py"
timeout = 30

[python.rename]
locals = true
module_symbols = true
module_variables = false
preserve = ["main", "self", "cls"]
preserve_patterns = ["__*__"]
skip_dynamic_modules = true

[python.strings]
min_length = 1
codec = "hmac"

[python.opaque]
probability = 0.5

[python.flatten]
min_statements = 3
```

`input`, `output`, and `mapping` are resolved relative to the config file.

### 3.3 Obfuscation modes

Modes are *baselines*, not locks.  A config can select one preset and still
override individual passes or plugin options; the GUI starts from a preset and
lets you edit every field.

| Mode | Passes | Intended use |
| --- | --- | --- |
| `safe` | rename, strings | Libraries and dependencies where public names must survive. |
| `balanced` | rename, opaque, strings | Default application build; module functions/classes keep their names. |
| `aggressive` | flatten, rename, opaque, strings | Closed single-file app or fully bundled program. |
| `maximum` | flatten, rename, opaque, strings + module variables | Whole-program build with no external imports by name. |

```bash
proteus modes
proteus obfuscate -c configs/python.toml --mode safe
```

`--mode` on the CLI **forces** the preset and ignores plugin options written in
the config.  In a TOML file, `[project].mode` only supplies defaults: explicit
`passes`, `[python.rename]`, `[python.strings]`, and so on win.  The mode name is
written to the build summary but does not alter determinism; the seed and mapping
still control every decision.  String presets also set `chunk_size` /
`decoder_variants` as described in section 4.2.

### 3.4 Desktop GUI

```bash
proteus gui
# or, after installation:
proteus-gui
```

The window is split into a compact left sidebar and a right workspace.  A
language selector in the top-right corner switches the interface between
English and Russian; the choice is applied to static widgets in place, dynamic
messages and dialogs, and is persisted as `ui_language` in the GUI state file.
`proteus gui --lang ru` forces Russian for one session, and `PROTEUS_LANG=ru`
sets the initial language when no saved choice exists.
The sidebar holds the settings you change on every build: input, output,
language, mode, seed, mapping path, and the **Run build** / **Dry run** actions.
The workspace has four tabs:

* **Preview** — generated source with a unified diff against the original;
* **Log** — build messages, warnings, and per-file errors;
* **History** — the last 30 builds (dry runs included) with their language,
  mode, status, output path, and mapping path;
* **Settings** — config load/save, profiles, recent configs, pass selection, and
  per-plugin options (rename, strings, opaque, flatten, validation).

A **Mapping viewer** opens from the sidebar or the Log tab.  It lists every
`original -> generated` decision, filters across all columns, copies a generated
name, and exports the table as JSON or Excel-friendly CSV.  Its **Compare…**
button loads a second mapping and shows added, removed, and changed identifiers
side by side; the comparison can be narrowed to changes only and exported as
CSV.  The mapping is a build secret: exports are for debugging and audits, not
for shipping.

The **History** tab can restore the exact form state of a past build, open its
output directory, open its mapping (including the comparison view), and compare
the selected build with the previous build that saved a mapping.  History
entries contain settings and paths only — never generated code — and are capped
at 30 entries.  Use **Clear history** to remove them.

Builds execute in a worker thread, so the window stays responsive; log records
and results are forwarded to the Tk event loop through a queue.  Saved GUI
configs use absolute paths so they can be loaded from any working directory.
Profiles, recent configs, build history, and the last form state are stored in
`~/.proteus/gui.json` as a small JSON document; deleting that file resets the GUI
state.  On a headless machine the command exits with a clear "graphical display
required" error instead of crashing.

### 3.5 Efrix (Tauri GUI)

A second desktop frontend, **Efrix**, lives in [`tauri-gui/`](tauri-gui/README.md).
It is a Tauri v2 application (Rust + React + TypeScript + Tailwind) with the same
build controls: Start/Stop, file and folder pickers, target language, plugin
checkboxes, an aggressiveness slider, progress, live logs, and input/output file
lists.  An EN/RU switch in the top-right corner translates the whole interface
and remembers the choice.  The Rust backend contains no obfuscation logic; it
writes the generated TOML config, runs the external `ProteusCLI` with
`std::process::Command`, and streams stdout/stderr back through Tauri events.

**Ready to run (Windows x64).**  Download the installer from the
[Releases page](https://github.com/maximpopa36-beep/obfuscator-gui/releases/latest)
— it installs the GUI together with the obfuscation engine and creates desktop
and Start Menu shortcuts.  No compiler, Python, or package manager is needed.
A portable copy also ships in [`Efrix/`](Efrix): double-click `Efrix.lnk` in the
project root, or run `Efrix/Efrix.exe` directly.

```bash
cd tauri-gui
npm install
npm run tauri:dev
```

The Tauri app is additive: the Python/Tkinter GUI remains available and
unchanged.  See [`tauri-gui/README.md`](tauri-gui/README.md) for the IPC
contract, progress protocol, and build requirements (Rust, MSVC Build Tools,
and WebView2).

### 3.6 Building the executables

The cross-platform driver runs the Roslyn bridge build, Node bundling, tests, and
both PyInstaller specs:

```bash
python -m pip install -e ".[build]"
python packaging/build.py
# optional flags:
python packaging/build.py --only cli --skip-tests --no-node
```

`packaging/build.py` builds `bridge/csharp/bin` when the .NET SDK and its Roslyn
assemblies are present, then runs `packaging/bundle_node.py`, the test suite, and
PyInstaller.  The C# project restores `Mono.Cecil` from NuGet, so the first build
needs network access (or a populated NuGet cache); the resulting `Mono.Cecil.dll`
is copied next to the tool and bundled with the executables.  The result is
`dist/Proteus` and `dist/ProteusCLI` (`.exe` on
Windows).  The specs copy the whole `bridge/` directory (including
`node_modules`) into the one-file archive and add hidden imports for every
built-in plugin, because the registry loads plugins dynamically with
`importlib`.  When `packaging/vendor/node/` exists, it is embedded as `node/`.
The vendor and Roslyn output directories are gitignored, so a release build
recreates them.

The GitHub Actions workflow (`.github/workflows/build.yml`) runs the same driver
on Windows, macOS, and Linux with JDK 17, Node.js 20, and .NET 8, then uploads
the executables as artifacts.  Neither executable bundles the Java or .NET
toolchains.

---

## 4. Python plugin

Backend: CPython's built-in `ast` module.  No Node, Java, or .NET toolchain is
required for the Python path.

### 4.1 Identifier renaming

`analysis.py` builds lexical scopes and answers, for every `Name` node, which
binding it refers to.  `renamer.py` renames bindings only when it can prove the
change is local:

* function parameters and local variables;
* nested functions/classes inside a function;
* module-level functions/classes when `module_symbols = true`;
* `nonlocal`/`global` declarations are rewritten when their target changed;
* closures, comprehensions, `except ... as`, walrus expressions, and structural
  pattern captures are resolved through the same scope chain.

Preserved by default:

* imports and imported names;
* class attributes and methods (renaming attributes without whole-program
  attribute analysis would break public APIs and reflection);
* comprehension target names;
* `__all__` exports;
* dunder names and configured exceptions;
* modules that use `eval`, `exec`, `globals`, `locals`, or `vars`
  (`skip_dynamic_modules = true`).

Module-level renaming is opt-in.  When the input is a directory, `package.py`
builds a package index before any file is transformed, pre-allocates module
symbol names in the shared mapping, and rewrites cross-file imports.  The
rewriting is deliberately conservative:

* only exact module names that exist inside the input tree are touched;
* `from mod import name` becomes `from mod import _new as name`, so downstream
  code keeps the original local binding;
* `import pkg.mod as alias` and `pkg.mod.name` attribute chains are updated;
* `from mod import *` disables renaming for the target module;
* modules using `eval`, `exec`, `globals`, `locals`, or `vars` are not renamed;
* ambiguous `from pkg import submodule` forms are left alone.

For a library keep `module_symbols = false`; for a bundled application enable
it.  Exported names in `__all__` are never renamed.

### 4.2 String-constant encryption

Payload strings become calls to generated per-module decoders.  The default
`hmac` codec is an HMAC-SHA256 counter-mode stream, and every literal is split
into random chunks of at most `chunk_size` UTF-8 bytes (0 keeps one payload):

```python
_string_key = bytes.fromhex("...")

def _0x...(_s, _n):
    _o = bytearray()
    for _p in range(len(_s)):
        _d = __import__("base64").b64decode(_s[_p])
        _nonce = bytes.fromhex(_n[_p])
        for _i in range(0, len(_d), 32):
            _o.extend(
                _a ^ _b
                for _a, _b in zip(
                    _d[_i : _i + 32],
                    __import__("hmac").new(
                        _string_key,
                        _nonce + (_i // 32).to_bytes(4, "big"),
                        __import__("hashlib").sha256,
                    ).digest(),
                )
            )
    return _o.decode("utf-8", "surrogatepass")
```

Each chunk carries an independent 8-byte nonce; the module carries one random
32-byte key.  Set `codec = "xor"` for the legacy per-chunk XOR+Base64 format
(the key array is passed alongside the payload array).

`decoder_variants` (1–8) emits that many semantically equivalent runtime
decoders and assigns one to every call site, so a single decoder signature or
AST pattern does not cover the file:

```toml
[python.strings]
min_length = 1
codec = "hmac"          # or "xor"
chunk_size = 16         # bytes per encrypted chunk; 0 = one payload
decoder_variants = 3    # 1..8
```

Mode presets choose `safe` 32/2, `balanced` 16/3, `aggressive` 8/4, and
`maximum` 4/5 for chunk size / decoder variants.  Both codecs and all decoder
variants are deterministic from the seed and the mapping.  The decoders are
inserted after the module docstring and `from __future__` imports but before
executable code.

The JavaScript backend implements the same chunking and polymorphic-decoder
scheme in `bridge/obfuscate.js`; `[javascript.strings]` accepts the same three
keys.

The pass deliberately leaves protocol strings readable to preserve behaviour:

* module/class/function docstrings;
* `__all__`, `__slots__`, `__match_args__`, `__annotations__`, `__doc__`;
* annotations (including string forward references);
* `match` pattern literals;
* f-strings (their literal parts are not encrypted in this version);
* type-helper names such as `TypeVar`, `NewType`, `cast`, `Literal`;
* keys inside `typing.Literal` / `typing.Annotated`.

Both codecs are **reversible obfuscation, not modern cryptography**.  The key is
present in the binary.  The plugin boundary makes a real AEAD/ChaCha20 codec a
local change to `strings.py`.

### 4.3 Opaque predicates / dead code

One module-level random integer is emitted.  Functions selected by
`probability` receive:

```python
if _seed * (_seed + 1) % 2 == 0:   # always true for integers
    pass
else:
    _dead = ...                    # never executed
```

The predicate is runtime-dependent (not a literal `True`), and the dead branch
contains no side effects.  This is cheap obfuscation, not a cryptographic
guarantee against a determined analyst.

### 4.4 Control-flow flattening

Enabled only for functions whose bodies are straight-line simple statements.
A random state variable and a `while True` dispatch chain execute the original
statements in order.  Functions containing `if`, loops, `try`, `with`,
`yield`/`await`, `global`/`nonlocal`, imports, or nested definitions are skipped.
The last block contains an explicit `break`, so it executes exactly once.

This is intentionally conservative.  A production CFG flattener must model
exception regions, `break`/`continue`, generators, and async suspension points.

### 4.5 Pass order

Recommended:

```toml
passes = ["flatten", "rename", "opaque", "strings"]
```

* `flatten` before `rename` lets the renamer include generated state variables in
  its scope analysis.
* `opaque` before `strings` keeps the generated decoder out of dead-code
  injection.
* `strings` last keeps the decoder's own `"base64"` string unencrypted.

The plugin supports other orders, but the invariants above are easier to reason
about with the recommended one.

---

## 5. Language backends

### JavaScript / TypeScript (implemented)

The JavaScript plugin is a real backend, not a placeholder.  Python owns
configuration, seeds, mapping, discovery, and output; `bridge/obfuscate.js` owns
the Babel AST, scope analysis, transforms, and printer.

1. `@babel/parser` parses `.js`, `.mjs`, `.cjs`, `.jsx`, `.ts`, and `.tsx` with
   the matching plugins.
2. `@babel/traverse` renames bindings through `path.scope.rename`, so references,
   closures, and shadowing stay correct.  Exported names are preserved.
3. String encryption, opaque predicates, and straight-line flattening operate on
   the Babel AST.
4. `@babel/generator` prints the code, and the bridge re-parses its own output
   before returning it.

The Python plugin keeps one bridge process alive for the whole build.  It
exchanges newline-delimited JSON: one request and one response per file.  Node
and Babel initialize once, and a transform error is returned for that file
without killing the process.  If the bridge does crash, the next request starts
it lazily.  Determinism comes from the master seed plus the relative filename.

Requirements:

```bash
cd bridge
npm install
node obfuscate.js --self-test
```

Node.js must be on `PATH` or overridable with `PROTEUS_NODE`.  The executables
bundle the bridge and its installed `node_modules`; they also embed Node itself
when `packaging/bundle_node.py` ran before the build.  Set
`PROTEUS_BABEL_BRIDGE` to override the bridge directory (for example when testing
a modified bridge).

### Java (implemented, bytecode)

The Java plugin consumes compiled `.class` files and `.jar` archives, not source
code.  `java/classfile.py` implements the parts of the JVM class-file format that
renaming needs (constant pool, fields, methods, attributes, `EnclosingMethod`,
`MethodParameters`, `LocalVariableTable`) and preserves every unknown attribute
byte-for-byte.  It never rewrites instruction offsets, so a renamed class is
structurally identical to the original.

`rename` renames **private fields and private methods** and updates the constant
pool references that point at them, including references from nestmates and
helper classes in the same build.  `rename.locals = true` additionally renames
debug-only local and parameter names.  The following are deliberately skipped:

* public, protected, and package-private members (external call sites);
* constructors, `<clinit>`, and names containing `$` or `<`;
* classes implementing `java.io.Serializable`, records, `module-info`, and
  classes with nest attributes;
* members carrying runtime-visible/invisible annotations;
* native methods;
* `main` (and any names listed in `rename.preserve`).

Optional whole-program class renaming is controlled by `rename.classes`:

* `"none"` (default) keeps every class name;
* `"package"` renames package-private classes only — they cannot be referenced
  from another package without reflection;
* `"all"` also renames public classes, which is only safe for a closed-world
  build where every caller is obfuscated together.

In all modes, system classes, serializable classes, records, and preserved names
are skipped.  Renamed `.class` files (and `.class` entries inside a `.jar`) are
written under their new names, and `CONSTANT_Class`, descriptors, generic
signatures, `InnerClasses`, and nest references are rewritten.  Class names in
string literals or annotations are not rewritten.

Example:

```toml
[project]
language = "java"
passes = ["rename"]

[java.rename]
members = "private"   # or "none"
classes = "package"   # "none" | "package" | "all"
locals = false
preserve = ["main"]
```

`members` accepts only `"private"` or `"none"`: package-wide *member* renaming
would need whole-program hierarchy analysis to stay sound.  Java supports only
the `rename` pass; modes that require strings/opaque/flatten raise
`UnsupportedPassError`.

### C# (implemented, Roslyn source and Mono.Cecil assemblies)

The C# plugin drives a small .NET tool with two front ends:

* **source** (`.cs`) uses the Roslyn assemblies that ship inside the .NET SDK.
  The tool keeps a semantic model, which makes renaming reference-safe across
  scopes, shadowing, `var`, tuples, pattern variables, query clauses, local
  functions, and object initializers;
* **assemblies** (`.dll`, `.exe`) use `Mono.Cecil` to rewrite metadata directly.
  The project restores `Mono.Cecil` from NuGet on first build; the tool refuses
  strong-named and mixed-mode assemblies instead of producing a broken file.

Default source `rename` renames local variables, query variables, local
functions, and parameters of non-public members.  `rename.members = true`
additionally renames private fields and private methods.  The following are
skipped:

* public/protected/internal parameters (named-argument call sites);
* record types, partial types, and compiler-generated symbols;
* the static entry point `Main`;
* `nameof(...)` arguments, whose value is the source spelling;
* names listed in `rename.preserve` (default `["value"]`).

```toml
[project]
language = "csharp"
passes = ["rename"]

[csharp.rename]
locals = true
parameters = true
members = false
preserve = ["value"]
```

For an assembly input the same options apply to metadata names:

* `members = true` renames private fields and private ordinary methods;
* `parameters = true` renames parameter names of private methods;
* public/internal members, constructors, `Main`, virtual/override methods,
  P/Invoke and runtime methods, special-name accessors, members with custom
  attributes, and compiler-generated names are preserved;
* serializable types, enums, interfaces, delegates, and types carrying
  serialization interfaces are skipped;
* local variable names are not rewritten: without a portable PDB they are debug
  data outside the assembly metadata (`locals` produces an explicit warning).

The pipeline writes the rewritten assembly next to the other outputs but does
not copy adjacent files such as `*.runtimeconfig.json`, `*.deps.json`, or native
dependencies.  Build a runnable output directory by copying those files (or
publish the project) when the assembly is an application.

The tool is discovered from `PROTEUS_CSHARP_TOOL`, the bundled `bridge/csharp/bin`
directory, or `~/.proteus/csharp`, and is rebuilt when its sources are newer.
Set `PROTEUS_DOTNET` to select a specific `dotnet` executable and
`PROTEUS_ROSLYN_DIR` to point at an SDK `Roslyn/bincore` directory.  The build
process is long-lived (one process per build, NDJSON per file), mirroring the
JavaScript bridge.  C# supports only the `rename` pass.

Reflection, serialization attributes, XAML/designer wiring, and `nameof`-based
protocols still observe original member names; enable `members` only for code
you control end to end.  Strong-named assemblies keep their identity and must be
re-signed after a rename in a dedicated step; this backend currently rejects
them.

---

## 6. Correctness and validation

Every plugin should:

1. compile/re-parse its own output in `validate()`;
2. preserve protocol strings and public API names;
3. reject or skip constructs it cannot prove safe;
4. expose a runtime validation command:

```toml
[project.validation]
compile = true
command = "python -m unittest discover -s tests_runtime -v"
timeout = 120
```

The command runs after a successful build with the output directory as cwd.
`shell=True` is used for convenience, so only run trusted configuration files.

The repository test suite includes execution-equivalence tests for renaming,
closures, `nonlocal`, comprehensions, string protocol exclusions, opaque
predicates, flattening, determinism, and mapping persistence.  It also covers
package-wide import rewriting, both string codecs, JavaScript execution through
the Babel bridge, Java `.class`/`.jar` round-trips and execution, C# Roslyn
renaming and execution, mapping comparison, TOML round-trips, mode presets, and
the CLI.  JavaScript, Java, and C# tests skip automatically when Node.js, a JDK,
or the .NET SDK is unavailable.

```bash
# PowerShell
$env:PYTHONPATH="src"; python -m unittest discover -s tests -v

# POSIX
PYTHONPATH=src python -m unittest discover -s tests -v
```

---

## 7. Known limitations

* `ast.unparse` discards comments and original formatting; only a shebang is
  preserved.
* String forward-reference annotations are not rewritten; use
  `from __future__ import annotations` or avoid renaming forward-referenced
  names.
* Package rewriting covers exact modules inside the input tree.  Dynamic
  imports, `importlib`, registries keyed by name, star imports, and ambiguous
  package attributes deliberately disable renaming.
* Class attributes, methods, enum members, and dataclass field names are
  preserved.
* Reflection, `inspect`, pickling, `__qualname__`, and `nameof`-style metadata
  observe renamed symbols.
* Python flattening handles only straight-line function bodies.
* f-strings are not encrypted.
* HMAC-SHA256 and XOR string codecs are reversible obfuscation, not encryption;
  the mapping and seed are build secrets.
* JavaScript requires Node.js on `PATH` unless the executable was built with
  `packaging/bundle_node.py`.
* Java renames private bytecode members plus optional debug names and opt-in
  package/all class names.  Class renaming is closed-world: reflection lookups,
  serialization, string-literal class names, and annotations are not rewritten,
  which limits how much obfuscation Java receives.
* C# source mode renames source-level locals/parameters and (opt-in) private
  members; the project must be rebuilt after obfuscation.  C# assembly mode
  rewrites private metadata names with Mono.Cecil, refuses strong-named and
  mixed-mode assemblies, and leaves local debug names, public members, and
  reflection/serialization lookups untouched.
* JavaScript flattening is conservative and applies only to straight-line
  function bodies.
* Selecting a mode in the GUI resets the pass checkboxes and option fields to the
  preset; it does not merge your previous edits.  The TOML `mode` key is a
  baseline and explicit values still override it.
* The GUI preview shows generated source and a diff; the mapping viewer is
  read-only (with JSON/CSV export and file-to-file comparison).  Profiles and
  history store form settings and paths, not produced output; review the diff and
  run the validation command before publishing a build.

---

## 8. Security and legal notes

* **Obfuscation is not encryption.**  A client-side key, mapping, or decoder is
  recoverable by an analyst who controls the device.
* Never ship `mapping.json` or the master seed with the build artifact.
* Treat configuration files as code: the validation command is executed.
* Pin parser/build dependencies (Babel, ASM, Roslyn) and review their supply
  chain.
* Check the license and terms of the software you obfuscate; some licenses
  require corresponding source or prohibit certain distribution models.
* This project is provided under the MIT license, without warranty.

## License

MIT.  See [LICENSE](LICENSE).
