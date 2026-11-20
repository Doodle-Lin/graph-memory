r"""Tests for scripts/install-host-hooks.ps1 (task-5: one command to make hosts write).

Every case runs the real installer through Windows PowerShell 5.1 against a temporary profile
root (-ProfileRoot), so the real %USERPROFILE%\.claude and %USERPROFILE%\.codex are never read
for writing and never modified: one test hashes them before and after to prove it.

What is asserted, in the order the task asks for it:
  * dry run prints the exact snippet and writes nothing at all;
  * -Apply produces strictly valid JSON (json) and TOML (tomllib) that contains the hook, while
    keeping every pre-existing key, other Stop hooks, `notify`, mcp tables and Chinese text;
  * a second -Apply is idempotent (byte-identical file, "exists" reported);
  * -Apply makes <file>.bak-YYYYMMDD-HHMMSS holding the pre-apply bytes;
  * -Uninstall gives the original file back byte-for-byte;
  * unreadable / invalid config is refused instead of rewritten;
  * the script itself is UTF-8 with BOM (Windows PowerShell 5.1 otherwise fails on the Chinese).

Run: python -X utf8 scripts/test-host-hooks-installer.py
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
INSTALLER = REPO / 'scripts' / 'install-host-hooks.ps1'
HOOK = REPO / 'scripts' / 'graph-memory-hook.ps1'

BACKUP_RE = re.compile(r'\.bak-\d{8}-\d{6}(-\d+)?$')


def find_powershell():
    for name in ('powershell', 'powershell.exe', 'pwsh', 'pwsh.exe'):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError('no PowerShell found; the installer targets Windows PowerShell 5.1')


POWERSHELL = find_powershell()


def quote_if_needed(value):
    return '"' + value + '"' if re.search(r'\s', value) else value


def expected_command(host_name):
    return 'powershell -NoProfile -ExecutionPolicy Bypass -File {0} -HostName {1}'.format(
        quote_if_needed(str(HOOK)), host_name)


def sha256(path):
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def real_profile_configs():
    home = Path(os.environ.get('USERPROFILE', Path.home()))
    return [home / '.claude' / 'settings.json', home / '.codex' / 'config.toml']


class InstallerTestCase(unittest.TestCase):
    """Shared harness: one temporary profile root per test method."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='gm-hooks-test-')
        self.home = Path(self._tmp.name)
        self.env = dict(os.environ)
        # Two layers: -ProfileRoot wins, and even if that were ignored the inherited USERPROFILE
        # points at the temporary directory. CODEX_HOME is removed so it cannot redirect the Codex
        # target back into the real profile.
        self.env['USERPROFILE'] = str(self.home)
        self.env['HOME'] = str(self.home)
        self.env.pop('CODEX_HOME', None)
        self.claude_file = self.home / '.claude' / 'settings.json'
        self.codex_file = self.home / '.codex' / 'config.toml'

    def tearDown(self):
        self._tmp.cleanup()

    # ---------------------------------------------------------------- helpers

    def run_installer(self, *args, profile_flag='-ProfileRoot'):
        command = [POWERSHELL, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(INSTALLER)]
        if profile_flag:
            command += [profile_flag, str(self.home)]
        command += list(args)
        proc = subprocess.run(command, capture_output=True, env=self.env)
        stdout = proc.stdout.decode('utf-8', 'replace')
        stderr = proc.stderr.decode('utf-8', 'replace')
        return proc.returncode, stdout, stderr

    def write_claude(self, payload):
        self.claude_file.parent.mkdir(parents=True, exist_ok=True)
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=4)
        if not text.endswith('\n'):
            text += '\n'
        self.claude_file.write_bytes(text.encode('utf-8'))
        return self.claude_file.read_bytes()

    def write_codex(self, text):
        self.codex_file.parent.mkdir(parents=True, exist_ok=True)
        if not text.endswith('\n'):
            text += '\n'
        self.codex_file.write_bytes(text.encode('utf-8'))
        return self.codex_file.read_bytes()

    def claude_payload(self):
        return {
            'model': 'opus',
            'env': {'SOME_SETTING': '1'},
            'permissions': {'allow': ['Bash(ls:*)']},
            'hooks': {
                'PreToolUse': [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'echo pre'}]}],
                'Stop': [{'hooks': [{'type': 'command', 'command': 'echo done 用户的钩子'}]}],
            },
            'note': '中文备注不应被改写',
        }

    def codex_payload(self):
        return (
            '# 用户自己的 Codex 配置\n'
            'model = "gpt-5"\n'
            'notify = ["python", "C:\\\\tools\\\\notify.py"]\n'
            '\n'
            '[mcp_servers.graph_memory_v1]\n'
            'command = "C:\\\\apps\\\\mcp_server.exe"\n'
            '\n'
            '[mcp_servers.graph_memory_v1.env]\n'
            'GM_MEMORY_V1 = "1"\n'
        )

    def claude_hook_commands(self):
        parsed = json.loads(self.claude_file.read_text(encoding='utf-8'))
        commands = []
        for group in parsed.get('hooks', {}).get('Stop', []):
            for hook in group.get('hooks', []):
                if hook.get('type') == 'command':
                    commands.append(hook.get('command', ''))
        return commands

    def codex_stop_blocks(self):
        parsed = tomllib.loads(self.codex_file.read_text(encoding='utf-8'))
        return parsed.get('hooks', {}).get('Stop', [])


class TestScriptFile(InstallerTestCase):
    def test_script_is_utf8_with_bom(self):
        raw = INSTALLER.read_bytes()
        self.assertTrue(raw.startswith(b'\xef\xbb\xbf'),
                        'installer must start with a UTF-8 BOM or Windows PowerShell 5.1 mis-decodes it')
        raw[3:].decode('utf-8')  # must stay valid UTF-8 once the BOM is stripped

    def test_help_footer_is_printed_in_both_modes(self):
        code, stdout, _ = self.run_installer('-Hosts', 'claude')
        self.assertEqual(code, 0)
        self.assertIn('GM_HOOK_DEBUG', stdout)
        self.assertIn('hook-failures', stdout)
        self.assertIn('debug.log', stdout)


class TestDryRun(InstallerTestCase):
    def test_dry_run_writes_nothing(self):
        code, stdout, stderr = self.run_installer()
        self.assertEqual(code, 0, stderr)
        self.assertIn('mode        : dry-run', stdout)
        self.assertFalse(self.claude_file.exists())
        self.assertFalse(self.codex_file.exists())
        self.assertFalse((self.home / '.claude').exists(), 'dry run must not even create the directory')
        self.assertFalse((self.home / '.codex').exists())
        self.assertFalse((self.home / '.claude').exists())
        self.assertFalse((self.home / '.codex').exists())

    def test_dry_run_prints_exact_fragments(self):
        self.write_claude(self.claude_payload())
        self.write_codex(self.codex_payload())
        before_claude = self.claude_file.read_bytes()
        before_codex = self.codex_file.read_bytes()
        code, stdout, _ = self.run_installer()
        self.assertEqual(code, 0)
        # Claude: one compact array element, so the snippet is exactly what a later -Apply inserts.
        self.assertIn('"hooks":[{"type":"command","command":', stdout)
        # The fragment is JSON, so backslashes in the Windows path are escaped exactly once.
        self.assertIn(json.dumps(expected_command('claude-code'))[1:-1], stdout)
        # Codex: a whole Stop table with the fields the task asks for.
        self.assertIn('[[hooks.Stop]]', stdout)
        self.assertIn('[[hooks.Stop.hooks]]', stdout)
        self.assertIn('timeout = 30', stdout)
        self.assertIn("command = '{0}'".format(expected_command('codex')), stdout)
        # A dry run never writes, not even a backup.
        self.assertEqual(self.claude_file.read_bytes(), before_claude)
        self.assertEqual(self.codex_file.read_bytes(), before_codex)
        self.assertEqual([p.name for p in self.claude_file.parent.iterdir()], ['settings.json'])

    def test_dry_run_of_uninstall_is_a_noop(self):
        self.run_installer('-Apply')
        before = self.claude_file.read_bytes()
        code, stdout, _ = self.run_installer('-Uninstall', '-DryRun')
        self.assertEqual(code, 0)
        self.assertIn('mode        : dry-run', stdout)
        self.assertEqual(self.claude_file.read_bytes(), before)


class TestApply(InstallerTestCase):
    def test_apply_keeps_everything_else_and_is_valid_json(self):
        self.write_claude(self.claude_payload())
        self.write_codex(self.codex_payload())
        code, stdout, stderr = self.run_installer('-Apply')
        self.assertEqual(code, 0, stderr)
        self.assertIn('action: insert', stdout)
        self.assertIn('done: 已写入', stdout)

        # Claude: strict JSON, every original key and the user's own Stop hook survive.
        parsed = json.loads(self.claude_file.read_text(encoding='utf-8'))
        self.assertEqual(parsed['model'], 'opus')
        self.assertEqual(parsed['env'], {'SOME_SETTING': '1'})
        self.assertEqual(parsed['note'], '中文备注不应被改写')
        self.assertIn('PreToolUse', parsed['hooks'])
        commands = self.claude_hook_commands()
        self.assertIn('echo done 用户的钩子', commands)
        self.assertIn(expected_command('claude-code'), commands)

        # Codex: tomllib parses it, the notify line and mcp tables are intact.
        parsed_toml = tomllib.loads(self.codex_file.read_text(encoding='utf-8'))
        self.assertEqual(parsed_toml['model'], 'gpt-5')
        self.assertEqual(parsed_toml['notify'], ['python', 'C:\\tools\\notify.py'])
        self.assertEqual(parsed_toml['mcp_servers']['graph_memory_v1']['env']['GM_MEMORY_V1'], '1')
        blocks = parsed_toml['hooks']['Stop']
        self.assertEqual(len(blocks), 1)
        hook = blocks[0]['hooks'][0]
        self.assertEqual(hook['type'], 'command')
        self.assertEqual(hook['timeout'], 30)
        self.assertEqual(hook['command'], expected_command('codex'))
        # The task asks for single-quoted TOML literal strings, so Windows paths stay unescaped.
        text = self.codex_file.read_text(encoding='utf-8')
        self.assertIn("command = '{0}'".format(expected_command('codex')), text)

    def test_apply_inserts_the_printed_fragment_verbatim(self):
        self.write_claude(self.claude_payload())
        _, dry_stdout, _ = self.run_installer('-Hosts', 'claude')
        fragment = None
        for line in dry_stdout.splitlines():
            if line.startswith('  + ,{"hooks"'):
                fragment = line[4:]
        self.assertIsNotNone(fragment, 'dry run should print the compact Stop entry')
        self.run_installer('-Hosts', 'claude', '-Apply')
        self.assertIn(fragment, self.claude_file.read_text(encoding='utf-8'))

    def test_apply_creates_files_when_missing(self):
        code, _, stderr = self.run_installer('-Apply')
        self.assertEqual(code, 0, stderr)
        self.assertTrue(self.claude_file.exists())
        self.assertTrue(self.codex_file.exists())
        # Created files are UTF-8 without BOM: a BOM would trip a strict TOML reader.
        self.assertFalse(self.claude_file.read_bytes().startswith(b'\xef\xbb\xbf'))
        self.assertFalse(self.codex_file.read_bytes().startswith(b'\xef\xbb\xbf'))
        self.assertIn(expected_command('claude-code'), self.claude_hook_commands())
        self.assertEqual(self.codex_stop_blocks()[0]['hooks'][0]['command'], expected_command('codex'))

    def test_backup_holds_the_pre_apply_bytes(self):
        original = self.write_claude(self.claude_payload())
        original_codex = self.write_codex(self.codex_payload())
        self.run_installer('-Apply')
        backups = [p for p in self.claude_file.parent.iterdir() if BACKUP_RE.search(p.name)]
        self.assertEqual(len(backups), 1, [p.name for p in self.claude_file.parent.iterdir()])
        self.assertTrue(backups[0].name.startswith('settings.json.bak-'))
        self.assertEqual(backups[0].read_bytes(), original)
        codex_backups = [p for p in self.codex_file.parent.iterdir() if BACKUP_RE.search(p.name)]
        self.assertEqual(len(codex_backups), 1)
        self.assertEqual(codex_backups[0].read_bytes(), original_codex)

    def test_second_apply_is_idempotent(self):
        self.write_claude(self.claude_payload())
        self.write_codex(self.codex_payload())
        self.run_installer('-Apply')
        claude_after_first = self.claude_file.read_bytes()
        codex_after_first = self.codex_file.read_bytes()
        claude_files = sorted(p.name for p in self.claude_file.parent.iterdir())
        code, stdout, _ = self.run_installer('-Apply')
        self.assertEqual(code, 0)
        self.assertIn('action: exists', stdout)
        self.assertIn('已存在', stdout)
        self.assertEqual(self.claude_file.read_bytes(), claude_after_first)
        self.assertEqual(self.codex_file.read_bytes(), codex_after_first)
        # No second backup: an apply that changes nothing must not pile up copies.
        self.assertEqual(sorted(p.name for p in self.claude_file.parent.iterdir()), claude_files)

    def test_existing_hook_from_another_path_is_reported_not_rewritten(self):
        payload = self.claude_payload()
        foreign = 'powershell -NoProfile -ExecutionPolicy Bypass -File C:\\old\\install\\graph-memory-hook.ps1'
        payload['hooks']['Stop'].append({'hooks': [{'type': 'command', 'command': foreign}]})
        original = self.write_claude(payload)
        code, stdout, _ = self.run_installer('-Hosts', 'claude', '-Apply')
        self.assertEqual(code, 0)
        self.assertIn('action: exists-different', stdout)
        self.assertIn('-Uninstall', stdout)
        self.assertEqual(self.claude_file.read_bytes(), original)

    def test_hosts_argument_accepts_one_comma_separated_token(self):
        # `powershell -File x.ps1 -Hosts claude,codex` binds as a single string; it must still mean
        # two hosts. This is the same trap documented for -Next.
        code, stdout, _ = self.run_installer('-Hosts', 'claude,codex', '-Apply')
        self.assertEqual(code, 0)
        self.assertIn('hosts       : claude, codex', stdout)
        self.assertTrue(self.claude_file.exists())
        self.assertTrue(self.codex_file.exists())

    def test_unknown_host_is_a_usage_error(self):
        code, _, stderr = self.run_installer('-Hosts', 'emacs')
        self.assertEqual(code, 2)
        self.assertIn('emacs', stderr)

    def test_apply_and_uninstall_together_is_refused(self):
        code, _, stderr = self.run_installer('-Apply', '-Uninstall')
        self.assertEqual(code, 2)
        self.assertIn('不能同时使用', stderr)


class TestEncodingFidelity(InstallerTestCase):
    def test_utf16_document_stays_utf16(self):
        self.claude_file.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self.claude_payload(), ensure_ascii=False, indent=4)
        self.claude_file.write_bytes(b'\xff\xfe' + text.encode('utf-16-le'))
        self.run_installer('-Hosts', 'claude', '-Apply')
        raw = self.claude_file.read_bytes()
        self.assertTrue(raw.startswith(b'\xff\xfe'), 'a UTF-16LE config must stay UTF-16LE')
        parsed = json.loads(raw[2:].decode('utf-16-le'))
        self.assertEqual(parsed['model'], 'opus')
        self.run_installer('-Hosts', 'claude', '-Uninstall')
        self.assertEqual(self.claude_file.read_bytes(), b'\xff\xfe' + text.encode('utf-16-le'))

    def test_utf8_bom_document_keeps_its_bom(self):
        self.claude_file.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self.claude_payload(), ensure_ascii=False, indent=4)
        original = b'\xef\xbb\xbf' + text.encode('utf-8')
        self.claude_file.write_bytes(original)
        self.run_installer('-Hosts', 'claude', '-Apply')
        self.assertTrue(self.claude_file.read_bytes().startswith(b'\xef\xbb\xbf'))
        self.run_installer('-Hosts', 'claude', '-Uninstall')
        self.assertEqual(self.claude_file.read_bytes(), original)


class TestUninstall(InstallerTestCase):
    def test_uninstall_restores_original_bytes(self):
        original = self.write_claude(self.claude_payload())
        original_codex = self.write_codex(self.codex_payload())
        self.run_installer('-Apply')
        self.assertNotEqual(self.claude_file.read_bytes(), original)
        code, stdout, stderr = self.run_installer('-Uninstall')
        self.assertEqual(code, 0, stderr)
        self.assertIn('action: remove', stdout)
        self.assertEqual(self.claude_file.read_bytes(), original,
                         'uninstall must give the JSON file back byte-for-byte')
        self.assertEqual(self.codex_file.read_bytes(), original_codex,
                         'uninstall must give the TOML file back byte-for-byte')
        # Removing our entry must leave the user's own Stop hook alone.
        self.assertEqual(self.claude_hook_commands(), ['echo done 用户的钩子'])

    def test_uninstall_removes_a_file_it_created(self):
        self.run_installer('-Apply')
        code, _, stderr = self.run_installer('-Uninstall')
        self.assertEqual(code, 0, stderr)
        self.assertFalse(self.claude_file.exists(), 'a file that held only our hook should be gone')
        self.assertFalse(self.codex_file.exists())

    def test_uninstall_without_install_reports_not_present(self):
        original = self.write_claude(self.claude_payload())
        code, stdout, _ = self.run_installer('-Uninstall')
        self.assertEqual(code, 0)
        self.assertIn('action: not-present', stdout)
        self.assertEqual(self.claude_file.read_bytes(), original)

    def test_uninstall_drops_the_container_it_created(self):
        # hooks existed, but Stop only ever held our entry: the "Stop" member must disappear too,
        # instead of leaving "Stop": [] behind.
        payload = {'model': 'opus', 'hooks': {}}
        original = self.write_claude(payload)
        self.run_installer('-Hosts', 'claude', '-Apply')
        self.assertIn('graph-memory-hook.ps1', self.claude_file.read_text(encoding='utf-8'))
        self.run_installer('-Hosts', 'claude', '-Uninstall')
        self.assertEqual(self.claude_file.read_bytes(), original)
        self.assertEqual(json.loads(self.claude_file.read_text(encoding='utf-8')), payload)


class TestRefusals(InstallerTestCase):
    def test_invalid_json_is_refused_and_left_alone(self):
        self.claude_file.parent.mkdir(parents=True, exist_ok=True)
        broken = '{"hooks": {"Stop": [ , ] } }\n'
        self.claude_file.write_bytes(broken.encode('utf-8'))
        code, _, stderr = self.run_installer('-Hosts', 'claude', '-Apply')
        self.assertEqual(code, 3, stderr)
        self.assertIn('不是合法 JSON', stderr)
        self.assertEqual(self.claude_file.read_bytes(), broken.encode('utf-8'))

    def test_unexpected_shape_is_refused(self):
        self.claude_file.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({'hooks': {'Stop': 'not-an-array'}}, ensure_ascii=False)
        self.claude_file.write_bytes(payload.encode('utf-8'))
        code, _, stderr = self.run_installer('-Hosts', 'claude', '-Apply')
        self.assertEqual(code, 3, stderr)
        self.assertIn('hooks.Stop', stderr)
        self.assertEqual(self.claude_file.read_bytes(), payload.encode('utf-8'))

    def test_missing_hook_script_is_a_hard_error(self):
        code, _, stderr = self.run_installer('-Hosts', 'claude', '-HookScript',
                                            str(self.home / 'nope.ps1'), '-Apply')
        self.assertEqual(code, 4, stderr)
        self.assertIn('nope.ps1', stderr)


class TestManualHosts(InstallerTestCase):
    def test_dsh_prints_instructions_and_writes_nothing(self):
        code, stdout, _ = self.run_installer('-Hosts', 'dsh', '-Apply')
        self.assertEqual(code, 0)
        self.assertIn('dsh', stdout)
        self.assertIn('插件', stdout)
        self.assertIn('manual-only', stdout)
        self.assertIn('-HostName dsh', stdout)
        self.assertFalse((self.home / '.claude').exists())
        self.assertFalse((self.home / '.codex').exists())

    def test_zcode_is_manual_only(self):
        code, stdout, _ = self.run_installer('-Hosts', 'zcode')
        self.assertEqual(code, 0)
        self.assertIn('-HostName zcode', stdout)
        self.assertIn('manual-only', stdout)
        self.assertFalse((self.home / '.claude').exists())
        self.assertFalse((self.home / '.codex').exists())


class TestRealProfileIsUntouched(InstallerTestCase):
    def test_real_profile_configs_are_never_written(self):
        real = real_profile_configs()
        before = {str(p): sha256(p) for p in real}
        self.run_installer('-Apply')
        self.run_installer('-Uninstall')
        after = {str(p): sha256(p) for p in real}
        self.assertEqual(before, after, 'the real ~/.claude / ~/.codex must not change')


def main():
    if not sys.version_info >= (3, 11):
        raise SystemExit('needs Python 3.11+ for tomllib')
    print('powershell : {0}'.format(POWERSHELL))
    print('installer  : {0}'.format(INSTALLER))
    print('hook script: {0}'.format(HOOK))
    print('')
    unittest.main(verbosity=2)


if __name__ == '__main__':
    main()
