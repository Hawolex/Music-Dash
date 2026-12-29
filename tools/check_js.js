// Review aid for the front end: lists every function in web/static/js that has
// no explaining comment on the line above it, every module without a header
// comment, every imported name a module never uses, and every name a module
// uses without importing or declaring it (a forgotten import, which otherwise
// only shows as an error when that line runs in the browser). Uses the acorn
// parser that ships inside Node, so nothing is installed.
//
//   node --expose-internals tools/check_js.js [static-root]
//
// Exit code 1 when something is listed, 0 when there is nothing to report.
const acorn = require('internal/deps/acorn/acorn/dist/acorn');
const walk = require('internal/deps/acorn/acorn-walk/dist/walk');
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(process.argv[2] || path.join(__dirname, '..', 'web', 'static'));

// Every .js file below a directory, vendored libraries left out.
function list(dir) {
  let out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out = out.concat(list(full));
    else if (entry.name.endsWith('.js')) out.push(full);
  }
  return out;
}

// Names a module may use without declaring them: what JavaScript itself and
// Node provide, plus the browser's own (Node does not know those).
const GLOBALS = new Set([...Object.getOwnPropertyNames(globalThis), 'undefined', 'arguments',
  'window', 'document', 'location', 'history', 'localStorage', 'sessionStorage', 'indexedDB', 'screen',
  'requestAnimationFrame', 'cancelAnimationFrame', 'getComputedStyle', 'matchMedia', 'innerWidth', 'innerHeight',
  'Audio', 'Image', 'MediaMetadata', 'FileReader', 'DOMParser', 'XMLHttpRequest',
  'HTMLElement', 'HTMLInputElement', 'Element', 'Node', 'CSS',
  'IntersectionObserver', 'ResizeObserver', 'MutationObserver']);

const isFunction = (node) => node && ['FunctionDeclaration', 'FunctionExpression', 'ArrowFunctionExpression'].includes(node.type);

// The findings of one file, as "path:line name [kind, N lines]" strings.
function check(file) {
  const name = path.relative(ROOT, file).replace(/\\/g, '/');
  const source = fs.readFileSync(file, 'utf8');
  const lines = source.split('\n');
  const comments = [];
  const ast = acorn.parse(source, { ecmaVersion: 'latest', sourceType: 'module', locations: true, onComment: comments });
  const found = [];

  const firstCode = ast.body[0] ? ast.body[0].loc.start.line : 1;
  if (!comments[0] || comments[0].loc.start.line !== 1 || firstCode === 1) found.push([0, `${name}:1 no header comment`]);

  // A function counts as explained when a comment of its own ends on the line
  // above it: not a trailing comment after code, and not a "-----" section banner.
  const byEndLine = new Map(comments.map((c) => [c.loc.end.line, c]));
  const explained = (line) => {
    const comment = byEndLine.get(line - 1);
    if (!comment || /^\s*[-=]{5,}/.test(comment.value)) return false;
    return lines[comment.loc.start.line - 1].slice(0, comment.loc.start.column).trim() === '';
  };
  const note = (label, node, line, kind) => {
    if (explained(line)) return;
    const length = node.loc.end.line - node.loc.start.line + 1;
    found.push([line, `${name}:${line} ${label}  [${kind}, ${length} lines]`]);
  };

  walk.ancestor(ast, {
    FunctionDeclaration(node, ancestors) {
      const parent = ancestors[ancestors.length - 2];
      const exported = parent && parent.type.startsWith('Export');
      note(node.id ? node.id.name : 'default', node, exported ? parent.loc.start.line : node.loc.start.line,
        exported ? 'export function' : 'function');
    },
    // const name = (...) => ...: exported ones always, others from four lines up.
    VariableDeclarator(node, ancestors) {
      if (!isFunction(node.init) || node.id.type !== 'Identifier') return;
      const declaration = ancestors[ancestors.length - 2];
      const parent = ancestors[ancestors.length - 3];
      const exported = parent && parent.type === 'ExportNamedDeclaration';
      const length = node.init.loc.end.line - node.init.loc.start.line + 1;
      if (!exported && length < 4) return;
      note(node.id.name, node.init, exported ? parent.loc.start.line : declaration.loc.start.line,
        exported ? 'export const' : 'const function');
    },
    MethodDefinition(node) { note(node.key.name, node.value, node.loc.start.line, 'method'); },
  });

  // Imported names that are never read: every name the module refers to
  // (expressions, and "export { name }") against what its imports bring in.
  const used = new Set();
  walk.simple(ast, {
    Identifier(node) { used.add(node.name); },
    ExportNamedDeclaration(node) { node.specifiers.forEach((s) => used.add(s.local.name)); },
  });
  for (const node of ast.body) {
    if (node.type !== 'ImportDeclaration') continue;
    for (const spec of node.specifiers) {
      if (!used.has(spec.local.name)) found.push([node.loc.start.line, `${name}:${node.loc.start.line} unused import ${spec.local.name}`]);
    }
  }
  // Names used but never brought in: every name read in an expression, or
  // assigned to, against the module's imports, its declarations (variables,
  // functions, classes, parameters; in any scope, so a name declared in
  // another function hides a miss) and the globals above. Each name is listed
  // once, at its first use.
  const declared = new Set();
  const firstUse = new Map();
  const use = (node) => { if (!firstUse.has(node.name)) firstUse.set(node.name, node.loc.start.line); };
  const PATTERN = ['ArrayPattern', 'ObjectPattern', 'Property', 'RestElement', 'AssignmentPattern'];
  walk.ancestor(ast, {
    // A name in a pattern is a declaration, unless the pattern is the target
    // of an assignment (x = 1, [a, b] = c, for (x of list)): that is a use.
    VariablePattern(node, ancestors) {
      let i = ancestors.length - 2;
      while (i > 0 && PATTERN.includes(ancestors[i].type)) i -= 1;
      const owner = ancestors[i].type;
      if (owner === 'AssignmentExpression' || owner.startsWith('ForIn') || owner.startsWith('ForOf')) use(node);
      else declared.add(node.name);
    },
    ImportDeclaration(node) { node.specifiers.forEach((s) => declared.add(s.local.name)); },
    Identifier: use,
  });
  for (const [id, line] of firstUse) {
    if (!declared.has(id) && !GLOBALS.has(id)) found.push([line, `${name}:${line} ${id} is used but not imported or declared`]);
  }
  return found.sort((a, b) => a[0] - b[0]).map((entry) => entry[1]);
}

const findings = list(path.join(ROOT, 'js')).sort().flatMap(check);
findings.forEach((line) => console.log(line));
console.log(`${findings.length} finding(s)`);
process.exit(findings.length ? 1 : 0);
