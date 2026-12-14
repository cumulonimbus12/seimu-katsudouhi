// HTML に直接書かれた <script> と、リポジトリ内の .js / .mjs ファイルの構文チェック。
// 実行はせず、構文として読めるかだけを確かめる。
// 使い方: node .github/scripts/check-js.mjs [ファイル ...]（引数がなければリポジトリ全体）
import { readFileSync, readdirSync } from "node:fs";
import { join, relative, resolve, dirname, extname } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const SKIP_DIRS = new Set([".git", "node_modules", ".github"]);

function walk(dir, out = []) {
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    if (e.isDirectory()) {
      if (!SKIP_DIRS.has(e.name)) walk(join(dir, e.name), out);
    } else if ([".html", ".htm", ".js", ".mjs"].includes(extname(e.name))) {
      out.push(join(dir, e.name));
    }
  }
  return out;
}

// クラシックスクリプトとして構文を確かめる（実行はしない）
function parseClassic(code, filename, lineOffset) {
  new vm.Script(code, { filename, lineOffset });
}

// モジュールとして構文を確かめる（実行はしない）
function parseModule(code, filename, lineOffset) {
  if (typeof vm.SourceTextModule === "function") {
    new vm.SourceTextModule(code, { identifier: filename, lineOffset });
  } else {
    // --experimental-vm-modules なしの場合は、関数本体として読めるかで代用する
    new vm.Script(`(async function(){\n${code}\n})`, { filename, lineOffset: lineOffset - 1 });
  }
}

const SCRIPT_RE = /<script\b([^>]*)>([\s\S]*?)<\/script\s*>/gi;
const attr = (attrs, name) => {
  const m = attrs.match(new RegExp(`\\b${name}\\s*=\\s*("([^"]*)"|'([^']*)'|([^\\s>]+))`, "i"));
  return m ? (m[2] ?? m[3] ?? m[4]) : null;
};
const JS_TYPES = new Set(["", "text/javascript", "application/javascript", "module"]);

const files = process.argv.length > 2 ? process.argv.slice(2).map((f) => resolve(f)) : walk(ROOT);
let checked = 0;
let errors = 0;

function report(file, line, message) {
  errors++;
  console.log(`::error file=${file},line=${line}::${message}`);
}

for (const path of files) {
  const rel = relative(ROOT, path) || path;
  const text = readFileSync(path, "utf8");
  if (/\.m?js$/.test(path)) {
    try {
      (path.endsWith(".mjs") ? parseModule : parseClassic)(text, rel, 0);
      checked++;
    } catch (e) {
      report(rel, lineOf(e, rel) ?? 1, `構文エラー: ${e.message}`);
    }
    continue;
  }
  for (const m of text.matchAll(SCRIPT_RE)) {
    const [, attrs, body] = m;
    if (attr(attrs, "src") !== null) continue; // 外部ファイル読み込みは対象外
    const type = (attr(attrs, "type") ?? "").trim().toLowerCase();
    const startLine = text.slice(0, m.index + m[0].indexOf(">") + 1).split("\n").length; // body が始まる行
    const lineOffset = startLine - 1;
    try {
      if (type === "application/ld+json" || type === "application/json" || type === "importmap") {
        JSON.parse(body);
      } else if (JS_TYPES.has(type)) {
        (type === "module" ? parseModule : parseClassic)(body, rel, lineOffset);
      } else {
        continue; // テンプレートなど JavaScript でないもの
      }
      checked++;
    } catch (e) {
      report(rel, lineOf(e, rel) ?? startLine, `<script>（${startLine}行目から）の構文エラー: ${e.message}`);
    }
  }
}

// 構文エラーの stack の先頭「ファイル名:行」から行番号を拾う
function lineOf(e, file) {
  const first = String(e.stack ?? "").split("\n", 1)[0];
  return first.startsWith(file + ":") ? Number(first.slice(file.length + 1)) || null : null;
}

console.log(`${checked} 個のスクリプトを確かめました。エラー ${errors} 件`);
process.exit(errors ? 1 : 0);
