"""Check references in a flat site snapshot. Never open URLs or execute delivered scripts."""
from html.parser import HTMLParser
import json
import os
import posixpath
from pathlib import Path
import re
import shutil
import subprocess
import unicodedata
from urllib.parse import unquote


SITE_NAME = re.compile(r"[\w -][\w .-]*\.(html|css|js|mjs|json|svg|md|txt)", re.I)
# Ignore comments and ordinary quoted strings (e.g. content: 'url(...)').
CSS = re.compile(r"""
    /\* .*? (?:\*/|$)
  | (?:@import\s+(?:url\(\s*)?|\burl\(\s*)
    (?:"([^"]*)"|'([^']*)'|([^\s)'";]+))
  | "(?:\\.|[^"\\])*" | '(?:\\.|[^'\\])*'
""", re.I | re.S | re.X)


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs = []
        self.styles = []
        self.scripts = []
        self.base = self.importmap = False
        self.skip = 0
        self.inline = None

    def handle_starttag(self, tag, attrs):
        a = {k: v or '' for k, v in attrs}
        if tag in ('template', 'noscript'):
            self.skip += 1
        if self.skip:
            return
        if 'style' in a:
            self.styles.append(a['style'])
        if tag == 'base' and 'href' in a:
            self.base = True
        elif tag == 'link' and 'stylesheet' in a.get('rel', '').lower().split():
            self.refs.append((a.get('href', ''), 'css'))
        elif tag in ('img', 'audio', 'video', 'source'):
            self.refs.append((a.get('src', ''), 'asset'))
        elif tag == 'script':
            self.inline = None
            kind = a.get('type', '').strip().lower().split(';')[0]
            if kind == 'importmap':
                self.importmap = True
            if kind not in ('', 'module', 'text/javascript', 'application/javascript', 'text/ecmascript'):
                return
            if 'src' in a:
                self.refs.append((a['src'], 'module' if kind == 'module' else 'script'))
            else:
                self.inline = dict(name='index.html', module=kind == 'module', code='')
                self.scripts.append(self.inline)

    def handle_endtag(self, tag):
        if tag in ('template', 'noscript') and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if self.skip:
            return
        if self.cdata_elem == 'style':
            self.styles.append(data)
        elif self.cdata_elem == 'script' and self.inline:
            self.inline['code'] += data


def scripts_check(files, scripts):
    node = shutil.which('node')
    if node and len(scripts) <= 100 and sum(map(len, files.values())) <= 512000:
        try:
            checker = Path(__file__).with_name('web_modules.cjs').resolve()
            proc = subprocess.run([node, '--experimental-vm-modules', '--max-old-space-size=64', str(checker)],
                input=json.dumps(dict(files=files, scripts=scripts)).encode(), cwd=checker.parent,
                env={k: os.environ[k] for k in ('SystemRoot', 'WINDIR') if k in os.environ},
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2)
            if not proc.returncode:
                return json.loads(proc.stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    return dict(issues=[], partial=True)


def check(parts):
    entries = [(name, text, part['id']) for part in parts for name, text in part['files'].items()]
    if not any(n == 'index.html' for n, _, _ in entries):
        return None
    if not all(SITE_NAME.fullmatch(n) for n, _, _ in entries):
        return dict(ok=None, summary='含子目录或不支持的文件名，未合并网页。请按分项检查目录结构。')
    files, owners, folded = {}, {}, {}
    for name, text, uid in entries:
        key = unicodedata.normalize('NFC', name).casefold()
        if key in folded:
            return dict(ok=False, summary=f'网页文件重名：{folded[key]} 和 {name}。请协调文件名和引用。')
        folded[key] = name
        files[name], owners[name] = text, uid
    page = Page()
    try:
        page.feed(files['index.html'])
        page.close()
    except (AssertionError, ValueError):
        return dict(ok=False, summary='index.html 标记无法解析，请检查页面结构。', target=owners['index.html'])
    if page.base:
        return dict(ok=None, site=True, summary='页面指定了 base，未验证资源路径和脚本。')
    issues, targets, seen = [], set(), set()
    loaded = set()
    partial = False
    styles = [('index.html', s) for s in page.styles]
    scripts = page.scripts

    def issue(source, detail):
        targets.add(owners.get(source))
        if len(issues) < 4:
            issues.append(f'{source}：{detail}'[:240])

    def reference(source, raw, kind):
        nonlocal partial
        raw = raw.strip()
        if not raw or raw.startswith(('#', 'data:')):
            return
        if raw.startswith(('/', 'var(')) or re.match(r'^[a-zA-Z][\w+.-]*:', raw) or any(c in raw for c in '{}$\\'):
            partial = True
            return
        name = unquote(re.split('[?#]', raw, 1)[0])
        name = posixpath.normpath(name)
        if name == '.' or (source, name, kind) in seen:
            return
        seen.add((source, name, kind))
        if name not in files:
            hint = folded.get(unicodedata.normalize('NFC', name.rsplit('/', 1)[-1]).casefold())
            issue(source, '找不到 '+name+('，请核对是否应为 '+hint if hint else ''))
        elif kind == 'css' and name not in loaded:
            loaded.add(name)
            styles.append((name, files[name]))
        elif kind in ('module', 'script'):
            scripts.append(dict(name=name, module=kind == 'module', code=files[name]))

    for raw, kind in page.refs:
        reference('index.html', raw, kind)
    # Imports append to this queue; each stylesheet is visited at most once.
    for source, css in styles:
        for match in CSS.finditer(css):
            if match.lastindex:
                reference(source, match.group(match.lastindex), 'css' if match[0].lower().startswith('@') else 'asset')
    modules = any(s['module'] for s in scripts)
    note = '已核对入口和本地资源引用'
    incomplete = partial
    if scripts:
        result = scripts_check(files, scripts) if not page.importmap else dict(issues=[], partial=True)
        for source, detail in result['issues']:
            issue(source, detail)
        if result['partial']:
            incomplete = True
            note += '；脚本或模块未完整检查'
        else:
            note += '、脚本语法'+('和模块导入导出' if modules else '')
    if partial:
        note += '；外部或动态路径未检查'
    if modules:
        note += '。模块网页请通过本地网页服务打开'
    report = dict(ok=not targets, partial=incomplete, site=True, summary='；'.join(issues) or note+'。')
    if len(targets) == 1 and None not in targets:
        report['target'] = next(iter(targets))
        report['available'] = '、'.join(list(files)[:24])[:500]
    return report
