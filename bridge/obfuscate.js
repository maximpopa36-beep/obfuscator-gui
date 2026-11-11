#!/usr/bin/env node
"use strict";

/*
 * Proteus Babel bridge.
 *
 * Protocol: one JSON request on stdin, one JSON response on stdout.
 *
 * Request:
 *   {code, filename, seed, passes, options}
 *
 * Response:
 *   {ok: true, code, names: [{scope, original, generated, kind}], warnings}
 *   {ok: false, error, stack}
 *
 * The bridge deliberately owns no persistent state.  The Python plugin sends a
 * file, records the returned names in the core mapping, and writes the emitted
 * code.  Keeping the process stateless makes failures isolated per file.
 */

const crypto = require("crypto");
const path = require("path");
const parser = require("@babel/parser");
const traverse = require("@babel/traverse").default;
const generate = require("@babel/generator").default;
const t = require("@babel/types");

const RESERVED = new Set([
  "arguments",
  "await",
  "break",
  "case",
  "catch",
  "class",
  "const",
  "continue",
  "debugger",
  "default",
  "delete",
  "do",
  "else",
  "enum",
  "eval",
  "export",
  "extends",
  "false",
  "finally",
  "for",
  "function",
  "if",
  "implements",
  "import",
  "in",
  "instanceof",
  "interface",
  "let",
  "new",
  "null",
  "package",
  "private",
  "protected",
  "public",
  "return",
  "static",
  "super",
  "switch",
  "this",
  "throw",
  "true",
  "try",
  "typeof",
  "undefined",
  "var",
  "void",
  "while",
  "with",
  "yield",
  "NaN",
  "Infinity",
]);

function parserPlugins(filename) {
  const extension = path.extname(filename).toLowerCase();
  const plugins = [
    "classProperties",
    "classPrivateProperties",
    "classPrivateMethods",
    "dynamicImport",
    "optionalChaining",
    "nullishCoalescingOperator",
    "topLevelAwait",
    "decorators-legacy",
  ];
  if (extension === ".ts" || extension === ".tsx") {
    plugins.push("typescript");
  }
  if (extension !== ".ts") {
    plugins.push("jsx");
  }
  return plugins;
}

function parseCode(code, filename) {
  return parser.parse(code, {
    sourceType: "unambiguous",
    allowReturnOutsideFunction: false,
    plugins: parserPlugins(filename),
  });
}

function hash32(text) {
  return crypto.createHash("sha256").update(text, "utf8").digest().readUInt32LE(0);
}

function mulberry32(seed) {
  let value = seed >>> 0;
  return function () {
    value = (value + 0x6d2b79f5) | 0;
    let result = Math.imul(value ^ (value >>> 15), 1 | value);
    result = (result + Math.imul(result ^ (result >>> 7), 61 | result)) ^ result;
    return ((result ^ (result >>> 14)) >>> 0) / 4294967296;
  };
}

function globToRegExp(pattern) {
  const escaped = pattern.replace(/[.+^${}()|[\]\\]/g, "\\$&");
  return new RegExp("^" + escaped.replace(/\*/g, ".*").replace(/\?/g, ".") + "$");
}

function makeContext(code, filename, seed) {
  const ast = parseCode(code, filename);
  const used = new Set();
  traverse(ast, {
    Identifier(p) {
      used.add(p.node.name);
    },
  });
  return {
    ast,
    filename,
    seed,
    used,
    rng: mulberry32(hash32(seed + "|" + filename)),
    names: [],
    warnings: [],
  };
}

function newName(ctx, original, kind) {
  let counter = 0;
  while (true) {
    const digest = crypto
      .createHash("sha256")
      .update(ctx.seed + "|js|" + ctx.filename + "|" + kind + "|" + original + "|" + counter)
      .digest("hex")
      .slice(0, 16);
    const candidate = "_0x" + digest;
    if (!ctx.used.has(candidate) && !RESERVED.has(candidate)) {
      ctx.used.add(candidate);
      return candidate;
    }
    counter += 1;
    if (counter > 10000) {
      throw new Error("unable to allocate a unique JavaScript identifier");
    }
  }
}

function lowerFirst(value) {
  return value ? value[0].toLowerCase() + value.slice(1) : value;
}

function exportNames(ast) {
  const names = new Set();
  function addDeclaration(node) {
    if (!node) return;
    if ((t.isFunctionDeclaration(node) || t.isClassDeclaration(node)) && node.id) {
      names.add(node.id.name);
    } else if (t.isVariableDeclaration(node)) {
      for (const declarator of node.declarations) {
        if (t.isIdentifier(declarator.id)) names.add(declarator.id.name);
      }
    }
  }
  traverse(ast, {
    ExportNamedDeclaration(p) {
      if (p.node.declaration) addDeclaration(p.node.declaration);
      for (const specifier of p.node.specifiers) {
        if (t.isExportSpecifier(specifier) && t.isIdentifier(specifier.local)) {
          names.add(specifier.local.name);
        }
      }
    },
    ExportDefaultDeclaration(p) {
      addDeclaration(p.node.declaration);
    },
  });
  return names;
}

function applyRename(ctx, options) {
  const opts = options.rename || {};
  const preserve = new Set(opts.preserve || []);
  const patterns = (opts.preserve_patterns || []).map(globToRegExp);
  const exported = exportNames(ctx.ast);
  const seen = new Set();
  const jobs = [];

  function preserved(name) {
    if (RESERVED.has(name) || preserve.has(name) || exported.has(name)) return true;
    if (/^__.*__$/.test(name)) return true;
    return patterns.some((pattern) => pattern.test(name));
  }

  function category(binding) {
    const bindingPath = binding.path;
    if (
      bindingPath.isImportSpecifier() ||
      bindingPath.isImportDefaultSpecifier() ||
      bindingPath.isImportNamespaceSpecifier()
    ) {
      return "import";
    }
    if (bindingPath.isFunctionDeclaration() || bindingPath.isClassDeclaration()) {
      return "symbol";
    }
    if (bindingPath.isVariableDeclarator()) return "variable";
    return binding.kind || "unknown";
  }

  traverse(ctx.ast, {
    Scopable(p) {
      const scope = p.scope;
      if (!scope) return;
      const program = scope.block.type === "Program";
      for (const [name, binding] of Object.entries(scope.bindings)) {
        if (seen.has(binding)) continue;
        seen.add(binding);
        if (binding.kind === "module" || !name || preserved(name)) continue;
        const kind = category(binding);
        if (kind === "import") continue;
        if (program) {
          if (kind === "symbol" && !opts.module_symbols) continue;
          if (kind === "variable" && !opts.module_variables) continue;
          if (kind !== "symbol" && kind !== "variable") continue;
        } else if (!opts.locals) {
          continue;
        }
        const generated = newName(ctx, name, kind);
        jobs.push({ scope, name, generated, kind });
      }
    },
  });

  for (const job of jobs) {
    try {
      job.scope.rename(job.name, job.generated);
      ctx.names.push({
        scope: String(job.scope.uid),
        original: job.name,
        generated: job.generated,
        kind: job.kind,
      });
    } catch (error) {
      ctx.warnings.push("rename skipped for " + job.name + ": " + error.message);
    }
  }
}

function shouldEncrypt(path) {
  const node = path.node;
  if (!node.value || node.value.length === 0) return false;
  const parent = path.parentPath;
  if (!parent) return true;
  if (
    parent.isImportDeclaration() ||
    parent.isExportNamedDeclaration() ||
    parent.isExportAllDeclaration()
  ) {
    return parent.node.source !== node;
  }
  if (parent.isDirective() || parent.isDirectiveLiteral()) return false;
  if (
    parent.isObjectProperty() &&
    parent.node.key === node &&
    !parent.node.computed
  ) {
    return false;
  }
  if (parent.isObjectMethod() && parent.node.key === node) return false;
  if (
    (parent.isClassProperty() || parent.isClassMethod()) &&
    parent.node.key === node
  ) {
    return false;
  }
  if (parent.isMemberExpression() && parent.node.property === node) return false;
  if (parent.isOptionalMemberExpression() && parent.node.property === node) return false;
  if (parent.isJSXAttribute()) return false;
  if (parent.isCallExpression()) {
    const callee = parent.node.callee;
    if (t.isIdentifier(callee, { name: "require" })) return false;
    if (callee.type === "Import") return false;
  }
  if (parent.isExportSpecifier() || parent.isImportSpecifier()) return false;
  return true;
}

function decoderSource(name, variant) {
  variant = variant % 3;
  if (variant === 1) {
    return (
      "function " +
      name +
      "(_p, _k) {" +
      'var _s = "", _o, _j = 0;' +
      "for (var _i = 0; _i < _p.length; _i++) _s += atob(_p[_i]);" +
      " _o = new Uint8Array(_s.length);" +
      "for (var _i = 0; _i < _p.length; _i++) {" +
      "var _b = atob(_p[_i]);" +
      "for (var _n = 0; _n < _b.length; _n++) { _o[_j] = _s.charCodeAt(_j) ^ _k[_i]; _j++; }" +
      "}" +
      "return new TextDecoder().decode(_o);" +
      "}"
    );
  }
  if (variant === 2) {
    return (
      "function " +
      name +
      "(_p, _k) {" +
      "var _parts = [];" +
      "for (var _i = 0; _i < _p.length; _i++) {" +
      "var _b = atob(_p[_i]), _c = new Uint8Array(_b.length);" +
      "for (var _n = 0; _n < _b.length; _n++) _c[_n] = _b.charCodeAt(_n) ^ _k[_i];" +
      "_parts.push(_c);" +
      "}" +
      "var _size = 0;" +
      "for (var _i = 0; _i < _parts.length; _i++) _size += _parts[_i].length;" +
      "var _o = new Uint8Array(_size), _j = 0;" +
      "for (var _i = 0; _i < _parts.length; _i++) { _o.set(_parts[_i], _j); _j += _parts[_i].length; }" +
      "return new TextDecoder().decode(_o);" +
      "}"
    );
  }
  return (
    "function " +
    name +
    "(_p, _k) {" +
    "var _size = 0;" +
    "for (var _i = 0; _i < _p.length; _i++) _size += atob(_p[_i]).length;" +
    "var _o = new Uint8Array(_size), _j = 0;" +
    "for (var _i = 0; _i < _p.length; _i++) {" +
    "var _b = atob(_p[_i]);" +
    "for (var _n = 0; _n < _b.length; _n++) _o[_j++] = _b.charCodeAt(_n) ^ _k[_i];" +
    "}" +
    "return new TextDecoder().decode(_o);" +
    "}"
  );
}

function applyStrings(ctx, options) {
  const opts = options.strings || {};
  const minLength = typeof opts.min_length === "number" ? opts.min_length : 1;
  const chunkSize =
    typeof opts.chunk_size === "number" && opts.chunk_size >= 0
      ? Math.floor(opts.chunk_size)
      : 16;
  let variantCount =
    typeof opts.decoder_variants === "number" ? Math.floor(opts.decoder_variants) : 3;
  variantCount = Math.max(1, Math.min(8, variantCount));
  const decoderNames = [];
  for (let index = 0; index < variantCount; index++) {
    decoderNames.push(
      newName(ctx, index === 0 ? "string_decoder" : "string_decoder_" + index, "runtime")
    );
  }
  let count = 0;

  traverse(ctx.ast, {
    StringLiteral(p) {
      if (p.node.value.length < minLength || !shouldEncrypt(p)) return;
      const bytes = Buffer.from(p.node.value, "utf8");
      const parts = [];
      let offset = 0;
      if (chunkSize <= 0 || bytes.length <= 1) {
        parts.push(bytes);
      } else {
        while (offset < bytes.length) {
          const size = 1 + Math.floor(ctx.rng() * chunkSize);
          parts.push(bytes.subarray(offset, offset + size));
          offset += size;
        }
      }
      const encoded = [];
      const keys = [];
      for (const part of parts) {
        const key = 1 + Math.floor(ctx.rng() * 255);
        const body = Buffer.from(part.map((byte) => byte ^ key)).toString("base64");
        encoded.push(t.stringLiteral(body));
        keys.push(t.numericLiteral(key));
      }
      const decoderName =
        decoderNames[Math.floor(ctx.rng() * decoderNames.length)];
      p.replaceWith(
        t.callExpression(t.identifier(decoderName), [
          t.arrayExpression(encoded),
          t.arrayExpression(keys),
        ])
      );
      count += 1;
      // Do not re-visit the replacement: otherwise its base64 argument would be
      // encrypted again, recursively and exponentially.
      p.skip();
    },
  });

  if (count > 0) {
    const decoders = [];
    for (let index = 0; index < decoderNames.length; index++) {
      decoders.push(
        parseCode(decoderSource(decoderNames[index], index), "decoder.js").program
          .body[0]
      );
    }
    ctx.ast.program.body.unshift(...decoders);
  }
}

function applyOpaque(ctx, options) {
  const opts = options.opaque || {};
  const probability = typeof opts.probability === "number" ? opts.probability : 0.35;
  if (probability <= 0) return;

  const seedName = newName(ctx, "opaque_seed", "runtime");
  const selected = [];
  traverse(ctx.ast, {
    Function(p) {
      const node = p.node;
      if (node.async || node.generator) return;
      if (!t.isBlockStatement(node.body)) return;
      if (ctx.rng() >= probability) return;
      selected.push(node);
    },
  });
  if (selected.length === 0) return;

  const deadName = newName(ctx, "dead_code", "runtime");
  for (const node of selected) {
    const predicate = t.binaryExpression(
      "===",
      t.binaryExpression(
        "%",
        t.binaryExpression(
          "*",
          t.identifier(seedName),
          t.binaryExpression("+", t.identifier(seedName), t.numericLiteral(1))
        ),
        t.numericLiteral(2)
      ),
      t.numericLiteral(0)
    );
    const statement = t.ifStatement(
      predicate,
      t.blockStatement([]),
      t.blockStatement([
        t.variableDeclaration("var", [
          t.variableDeclarator(t.identifier(deadName), t.numericLiteral(0)),
        ]),
      ])
    );
    node.body.body.unshift(statement);
  }

  const seedValue = 1 + Math.floor(ctx.rng() * 1000000);
  ctx.ast.program.body.unshift(
    t.variableDeclaration("var", [
      t.variableDeclarator(t.identifier(seedName), t.numericLiteral(seedValue)),
    ])
  );
}

function flattenable(statement) {
  return (
    t.isExpressionStatement(statement) ||
    t.isReturnStatement(statement) ||
    t.isThrowStatement(statement) ||
    t.isEmptyStatement(statement) ||
    t.isDebuggerStatement(statement)
  );
}

function applyFlatten(ctx, options) {
  const opts = options.flatten || {};
  const minimum = typeof opts.min_statements === "number" ? opts.min_statements : 3;
  if (minimum <= 0) return;

  traverse(ctx.ast, {
    Function(p) {
      const node = p.node;
      if (node.async || node.generator) return;
      if (!t.isBlockStatement(node.body)) return;
      const statements = node.body.body;
      if (statements.length < minimum) return;
      if (!statements.every(flattenable)) return;

      const stateName = newName(ctx, "flow_state", "runtime");
      const state = t.identifier(stateName);
      const cases = statements.map((statement, index) => {
        const consequent = [statement];
        if (index < statements.length - 1) {
          consequent.push(
            t.expressionStatement(
              t.assignmentExpression("=", t.identifier(stateName), t.numericLiteral(index + 1))
            )
          );
          consequent.push(t.continueStatement());
        } else {
          consequent.push(t.breakStatement());
        }
        return t.switchCase(t.numericLiteral(index), consequent);
      });

      const loop = t.whileStatement(
        t.booleanLiteral(true),
        t.blockStatement([
          t.switchStatement(state, cases),
          t.breakStatement(),
        ])
      );
      node.body.body = [
        t.variableDeclaration("var", [
          t.variableDeclarator(t.identifier(stateName), t.numericLiteral(0)),
        ]),
        loop,
      ];
    },
  });
}

function transform(request) {
  const ctx = makeContext(request.code, request.filename || "input.js", request.seed || "");
  const options = request.options || {};
  const passes = request.passes || ["rename", "opaque", "strings"];

  for (const pass of passes) {
    if (pass === "rename") applyRename(ctx, options);
    else if (pass === "strings") applyStrings(ctx, options);
    else if (pass === "opaque") applyOpaque(ctx, options);
    else if (pass === "flatten") applyFlatten(ctx, options);
    else throw new Error("unsupported JavaScript pass: " + pass);
  }

  const output = generate(
    ctx.ast,
    {
      comments: true,
      compact: false,
      retainLines: false,
      jsescOption: { minimal: true },
    },
    request.code
  );
  let code = output.code;
  if (!code.endsWith("\n")) code += "\n";

  // Re-parse our own output before returning it.  A Babel parse catches syntax
  // errors that a broken transform might introduce.
  parseCode(code, request.filename || "input.js");

  return { code, names: ctx.names, warnings: ctx.warnings };
}

function readStdin() {
  return new Promise((resolve, reject) => {
    const chunks = [];
    process.stdin.setEncoding("utf8");
    process.stdin.on("data", (chunk) => chunks.push(chunk));
    process.stdin.on("end", () => resolve(chunks.join("")));
    process.stdin.on("error", reject);
  });
}

async function selfTest() {
  const vm = require("vm");
  const source = [
    "function add(a, b) {",
    "  const total = a + b;",
    "  return total;",
    "}",
    'console.log(add(2, 3), "secret");',
  ].join("\n");
  const result = transform({
    code: source,
    filename: "self-test.js",
    seed: "self-test-seed",
    passes: ["flatten", "rename", "opaque", "strings"],
    options: {
      rename: { locals: true, module_symbols: true, module_variables: true },
      strings: { min_length: 1 },
      opaque: { probability: 1 },
      flatten: { min_statements: 2 },
    },
  });
  const sandbox = {
    atob: (value) => Buffer.from(value, "base64").toString("binary"),
    TextDecoder,
    Uint8Array,
    console: { log: (...args) => sandbox.output.push(args.join(" ")) },
    output: [],
  };
  vm.runInNewContext(source, sandbox);
  const expected = sandbox.output.join("\n");
  sandbox.output = [];
  vm.runInNewContext(result.code, sandbox);
  const actual = sandbox.output.join("\n");
  if (actual !== expected) {
    throw new Error("self-test output mismatch: " + expected + " != " + actual);
  }
  console.log("self-test ok");
  console.log(result.code);
}

function errorPayload(error) {
  return {
    ok: false,
    error: error && error.message ? error.message : String(error),
    stack: error && error.stack ? error.stack : null,
  };
}

async function serve() {
  // One JSON request per line, one JSON response per line.  The Python plugin
  // keeps this process alive for the whole build, so Node startup and Babel
  // module initialization happen once instead of once per file.
  const readline = require("readline");
  const rl = readline.createInterface({
    input: process.stdin,
    crlfDelay: Infinity,
  });
  let chain = Promise.resolve();
  rl.on("line", (line) => {
    if (!line.trim()) return;
    chain = chain.then(() => {
      try {
        const request = JSON.parse(line);
        const response = transform(request);
        process.stdout.write(JSON.stringify({ ok: true, ...response }) + "\n");
      } catch (error) {
        process.stdout.write(JSON.stringify(errorPayload(error)) + "\n");
      }
    });
  });
  await new Promise((resolve) => rl.on("close", resolve));
}

async function main() {
  if (process.argv.includes("--self-test")) {
    await selfTest();
    return;
  }
  if (process.argv.includes("--server")) {
    await serve();
    return;
  }
  try {
    const raw = await readStdin();
    const request = JSON.parse(raw);
    const response = transform(request);
    process.stdout.write(JSON.stringify({ ok: true, ...response }));
  } catch (error) {
    process.stdout.write(JSON.stringify(errorPayload(error)));
    process.exitCode = 1;
  }
}

main();
