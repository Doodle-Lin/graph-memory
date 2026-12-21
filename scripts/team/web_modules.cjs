// Parse and link in memory only. Never evaluate a module, run a script or load an import.
const vm = require('node:vm');
const {files, scripts} = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const issues = [], modules = new Map(), edges = [];
let partial = false;
const skip = Symbol('unresolved');
function parse(name, code, module) {
  try {
    return module ? new vm.SourceTextModule(code, {identifier:name}) : new vm.Script(code);
  } catch (err) {
    if (!(err instanceof SyntaxError)) throw err;
    issues.push([name, '脚本语法错误：' + err.message.slice(0, 120)]);
    throw skip;
  }
}
function resolve(spec, parent) {
  if (!/^\.\.?\//.test(spec)) { partial = true; throw skip; }
  let name;
  try { name = decodeURIComponent(new URL(spec, 'https://site.invalid/root/').pathname.slice(1)); }
  catch { partial = true; throw skip; }
  if (name.startsWith('root/')) name = name.slice(5);
  else name = '../' + name;
  if (!Object.hasOwn(files, name)) {
    issues.push([parent.identifier, '找不到模块 ' + spec.slice(0, 120)]);
    throw skip;
  }
  if (!/\.m?js$/i.test(name)) { partial = true; throw skip; }
  edges.push({from:parent.identifier, spec, name});
  if (!modules.has(name)) modules.set(name, parse(name, files[name], true));
  return modules.get(name);
}
(async () => {
  for (const {name, code, module} of scripts) {
    try {
      const parsed = parse(name, code, module);
      if (!module) continue;
      if (name !== 'index.html') modules.set(name, parsed);
      await parsed.link(resolve);
    } catch (err) {
      if (err === skip) continue;
      const match = /^The requested module '([^']+)' does not provide an export named '([^']+)'$/.exec(err.message);
      if (!match) { partial = true; continue; }
      const refs = edges.filter(e => e.spec === match[1]);
      const sources = new Set(refs.map(e => e.from));
      const dep = modules.get(refs[0]?.name);
      const names = dep?.status === 'linked' ? Object.getOwnPropertyNames(dep.namespace).slice(0, 12).join('、') : '';
      issues.push([sources.size === 1 ? [...sources][0] : '模块引用',
        `${match[1].slice(0,120)} 未导出 ${match[2].slice(0,80)}，请核对导入名称` +
        (names ? `。可用导出：${names.slice(0,120)}` : "")]);
    }
  }
  process.stdout.write(JSON.stringify({issues:issues.slice(0, 100), partial}));
})();
