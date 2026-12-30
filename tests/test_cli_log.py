"""Hook path integration: real service, real graph-memory-cli.exe, synthetic host payloads.

This covers the chain that P6-D adds — host hook -> CLI -> attribution -> work log — without a
model in the loop, so a failure here means the automation itself is broken rather than a model
declining to call a tool.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / 'src-tauri' / 'target' / 'debug'
FLAGS = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
SUFFIX = '.exe' if os.name == 'nt' else ''


class CliLogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='gm-cli-')
        self.root = Path(self.tmp.name)
        self.data = self.root / 'isolated'
        env = {k: v for k, v in os.environ.items() if not k.startswith('GM_')}
        self.proc = subprocess.Popen(
            [str(BIN / ('graph-memory-service' + SUFFIX)), '--data-dir', str(self.data)],
            cwd=self.root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=FLAGS)
        deadline = time.monotonic() + 15
        info = None
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                self.fail(self.proc.communicate()[1].decode(errors='replace'))
            try:
                info = json.loads((self.data / 'service.json').read_text())
                break
            except (OSError, ValueError):
                time.sleep(.05)
        self.assertIsNotNone(info, 'service did not advertise itself')
        env['GM_API_URL'] = info['api_url']
        self.env = env

    def tearDown(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.communicate(timeout=5)
        self.tmp.cleanup()

    def api(self, path, body=None):
        request = urllib.request.Request(
            self.env['GM_API_URL'] + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)

    def cli(self, *args, exe=None):
        result = subprocess.run(
            [str(exe or BIN / ('graph-memory-cli' + SUFFIX)), *args],
            cwd=self.root, env=self.env, capture_output=True, text=True, encoding='utf8', errors='replace', timeout=60,
            creationflags=FLAGS)
        return result.returncode, result.stdout, result.stderr

    def work_logs(self, project_id):
        return self.api('/api/v1/search', {'scope': 'project', 'project_id': project_id, 'kind': 'work_log'})

    def test_matched_cwd_writes_one_traceable_work_log(self):
        project = self.api('/api/v1/projects', {'name': 'Cli project', 'directory': 'E:\\work\\cli'})['id']
        code, out, err = self.cli('log', '--host', 'claude-code', '--session', 's-42',
                                  '--cwd', 'E:/work/cli', '--outcome', '修好了构建脚本',
                                  '--next', '补一条回归用例')
        self.assertEqual(code, 0, err)
        self.assertIn('project=' + project, out)
        logs = self.work_logs(project)['memories']
        self.assertEqual(len(logs), 1, logs)
        record = logs[0]
        self.assertEqual(record['kind'], 'work_log')
        self.assertEqual(record['source'], 'claude-code:s-42')
        self.assertEqual(record['work_log']['status'], 'in_progress')
        self.assertEqual(record['work_log']['next_steps'], ['补一条回归用例'])
        self.assertIn('修好了构建脚本', record['content'])
        self.assertIn('E:/work/cli', record['content'])

    def test_repeating_the_same_call_writes_nothing_new(self):
        project = self.api('/api/v1/projects', {'name': 'Repeat', 'directory': 'E:\\work\\repeat'})['id']
        for _ in range(2):
            code, _, err = self.cli('log', '--host', 'claude-code', '--session', 's-1',
                                    '--cwd', 'E:/work/repeat', '--outcome', '同一件事')
            self.assertEqual(code, 0, err)
        self.assertEqual(len(self.work_logs(project)['memories']), 1)
        # A different outcome in the same session is a different milestone, not a duplicate.
        code, _, err = self.cli('log', '--host', 'claude-code', '--session', 's-1',
                                '--cwd', 'E:/work/repeat', '--outcome', '换了一件事')
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.work_logs(project)['memories']), 2)

    def test_unmatched_folder_is_stated_not_guessed(self):
        code, out, err = self.cli('log', '--host', 'codex', '--session', 's-9',
                                  '--cwd', 'D:/no/such/project', '--outcome', '在别的地方干的活')
        self.assertEqual(code, 0, err)
        self.assertIn('项目待确认', out)
        self.assertTrue(self.api('/api/v1/search', {'scope': 'project', 'project_id': 'inbox'})['memories'])
        self.assertIn('项目待确认', self.api('/api/v1/search', {'scope': 'project', 'project_id': 'inbox'})['memories'][0]['content'])

    def test_bad_arguments_write_nothing(self):
        code, _, err = self.cli('log', '--host', 'claude-code', '--session', 's-1', '--outcome', '  ')
        self.assertEqual(code, 2, err)
        code, _, err = self.cli('log', '--host', 'claude-code', '--session', 's-1',
                                '--outcome', 'x', '--status', 'done')
        self.assertEqual(code, 2, err)
        code, _, err = self.cli('log', '--host', 'claude-code', '--session', 's-1',
                                '--outcome', 'x', '--date', '2026-02-30')
        self.assertEqual(code, 2, err)
        code, _, err = self.cli('log', '--host', 'claude-code', '--session', 's-1', '--outcome', 'x', '--nope')
        self.assertEqual(code, 2, err)
        self.assertEqual(self.api('/api/v1/search', {'scope': 'all'})['total'], 0)

    def test_dry_run_prints_the_request_and_writes_nothing(self):
        project = self.api('/api/v1/projects', {'name': 'Dry', 'directory': 'E:\\work\\dry'})['id']
        code, out, err = self.cli('log', '--host', 'dsh', '--session', 's-7',
                                  '--cwd', 'E:/work/dry', '--outcome', '只演练', '--dry-run')
        self.assertEqual(code, 0, err)
        body = json.loads(out)
        self.assertEqual(body['project_id'], project)
        self.assertTrue(body['event_id'].startswith('wl1:dsh:s-7:'))
        self.assertEqual(self.api('/api/v1/search', {'scope': 'all'})['total'], 0)

    def test_json_flag_returns_the_service_response(self):
        self.api('/api/v1/projects', {'name': 'Json', 'directory': 'E:\\work\\json'})
        code, out, err = self.cli('log', '--host', 'dsh', '--session', 's-3',
                                  '--cwd', 'E:/work/json', '--outcome', '结构化输出', '--json')
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload['memory']['kind'], 'work_log')
        self.assertEqual(payload['memory']['work_log']['outcome'], '结构化输出')

    def test_claude_stop_hook_script_redacts_and_records(self):
        # The hook runs under whichever PowerShell the host machine has; only Windows PowerShell
        # is guaranteed here, so do not assume pwsh.
        shell = shutil.which('pwsh') or shutil.which('powershell')
        if not shell:
            self.skipTest('no PowerShell host available to exercise the hook script')
        project = self.api('/api/v1/projects', {'name': 'Hooked', 'directory': self.root.as_posix()})['id']
        transcript = self.root / 'transcript.jsonl'
        transcript.write_text('\n'.join([
            json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': '先看一眼'}]}}),
            json.dumps({'type': 'assistant', 'message': {'content': [
                {'type': 'text', 'text': '改完了 hook 链路，token=abcdef123456 用完就撤。'}]}}),
        ]) + '\n', encoding='utf8', errors='replace')
        payload = json.dumps({'session_id': 'hook-session', 'cwd': str(self.root), 'transcript_path': str(transcript)})
        script = ROOT / 'scripts' / 'graph-memory-hook.ps1'
        result = subprocess.run(
            [shell, '-NoProfile', '-File', str(script), '-CliExe', str(BIN / ('graph-memory-cli' + SUFFIX))],
            input=payload, text=True, encoding='utf8', errors='replace', capture_output=True, timeout=120, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        logs = self.work_logs(project)['memories']
        self.assertEqual(len(logs), 1, logs)
        content = logs[0]['content']
        self.assertIn('改完了 hook 链路', content)
        self.assertNotIn('abcdef123456', content, 'the hook must not store a secret from the transcript')
        self.assertIn('已隐去', content)
        self.assertEqual(logs[0]['source'], 'claude-code:hook-session')


    def test_projects_lists_ids_and_says_why_attribution_is_unavailable(self):
        without = self.api('/api/v1/projects', {'name': 'No directory'})['id']
        self.api('/api/v1/projects', {'name': 'With directory', 'directory': 'E:\\work\\ids'})
        self.api('/api/v1/projects/inbox', {})
        code, out, err = self.cli('projects')
        self.assertEqual(code, 0, err)
        self.assertIn(without, out)
        self.assertIn('no work directory', out)
        self.assertIn('e:/work/ids', out)
        self.assertIn('inbox', out)
        self.assertIn('待归类', out)

    def test_adopt_prints_everything_another_host_needs_and_writes_nothing(self):
        code, out, err = self.cli('adopt', '--host', 'codex', '--format', 'toml')
        self.assertEqual(code, 0, err)
        self.assertIn('[mcp_servers.graph_memory_v1]', out)
        # TOML basic strings treat backslash as an escape, so a Windows path in double quotes is
        # invalid TOML ("Unescaped '\'"). The block must use literal single-quoted strings.
        self.assertIn("command = '", out)
        self.assertIn('GM_SERVICE_DIR', out)
        self.assertIn('mcp_server.exe', out)
        self.assertIn('kind=work_log', out)
        self.assertIn('-HostName codex', out)
        code, out, err = self.cli('adopt', '--host', 'dsh')
        self.assertEqual(code, 0, err)
        self.assertIn('mcpServers', out)
        code, _, err = self.cli('adopt', '--format', 'yaml')
        self.assertEqual(code, 2, err)
        self.assertEqual(self.api('/api/v1/search', {'scope': 'all'})['total'], 0)

    def test_hook_script_takes_explicit_host_parameters(self):
        # Any host that can run a command can write a record without piping a Claude payload.
        shell = shutil.which('pwsh') or shutil.which('powershell')
        if not shell:
            self.skipTest('no PowerShell host available to exercise the hook script')
        project = self.api('/api/v1/projects', {'name': 'Shell host', 'directory': self.root.as_posix()})['id']
        script = ROOT / 'scripts' / 'graph-memory-hook.ps1'
        result = subprocess.run(
            [shell, '-NoProfile', '-File', str(script),
             '-CliExe', str(BIN / ('graph-memory-cli' + SUFFIX)),
             '-HostName', 'codex', '-Outcome', '用显式参数接入', '-Cwd', str(self.root),
             '-Session', 'codex-1', '-Status', 'blocked', '-Next', '等测试库权限'],
            capture_output=True, text=True, encoding='utf8', errors='replace', timeout=120, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        logs = self.work_logs(project)['memories']
        self.assertEqual(len(logs), 1, logs)
        self.assertEqual(logs[0]['source'], 'codex:codex-1')
        self.assertEqual(logs[0]['work_log']['status'], 'blocked')
        self.assertEqual(logs[0]['work_log']['next_steps'], ['等测试库权限'])


    def test_hook_script_dry_run_writes_nothing(self):
        # The documentation's first check step claims it stores nothing; prove it.
        shell = shutil.which('pwsh') or shutil.which('powershell')
        if not shell:
            self.skipTest('no PowerShell host available to exercise the hook script')
        project = self.api('/api/v1/projects', {'name': 'Dry hook', 'directory': self.root.as_posix()})['id']
        script = ROOT / 'scripts' / 'graph-memory-hook.ps1'
        result = subprocess.run(
            [shell, '-NoProfile', '-File', str(script),
             '-CliExe', str(BIN / ('graph-memory-cli' + SUFFIX)),
             '-HostName', 'claude-code', '-Outcome', '演练不写库', '-Cwd', str(self.root),
             '-Session', 'dry-1', '-DryRun'],
            capture_output=True, text=True, encoding='utf8', errors='replace', timeout=120, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('event_id', result.stdout, result.stdout)
        self.assertEqual(self.work_logs(project)['memories'], [], 'dry run wrote a record')


    def test_codex_style_payload_uses_last_assistant_message(self):
        # Codex's Stop payload carries the final text directly and has no readable transcript for
        # our parser, so the hook must prefer it over the Claude transcript fallback.
        shell = shutil.which('pwsh') or shutil.which('powershell')
        if not shell:
            self.skipTest('no PowerShell host available to exercise the hook script')
        project_dir = self.root / 'codex-repo'
        project_dir.mkdir()
        project = self.api('/api/v1/projects', {'name': 'Codex payload', 'directory': project_dir.as_posix()})['id']
        payload = json.dumps({
            'hook_event_name': 'Stop', 'session_id': 'codex-thread-9', 'cwd': str(project_dir),
            'transcript_path': str(self.root / 'missing-rollout.jsonl'),
            'last_assistant_message': '改完 Codex 钩子，token=abcdef123456 已撤',
        })
        result = subprocess.run(
            [shell, '-NoProfile', '-File', str(ROOT / 'scripts' / 'graph-memory-hook.ps1'),
             '-CliExe', str(BIN / ('graph-memory-cli' + SUFFIX)), '-HostName', 'codex'],
            input=payload, text=True, encoding='utf8', errors='replace', capture_output=True, timeout=120, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        logs = self.work_logs(project)['memories']
        self.assertEqual(len(logs), 1, logs)
        self.assertIn('改完 Codex 钩子', logs[0]['content'])
        self.assertNotIn('abcdef123456', logs[0]['content'])
        self.assertEqual(logs[0]['source'], 'codex:codex-thread-9')

    def test_board_finds_the_default_library_without_any_gm_variable(self):
        # 用户敲 `gm` 时不会先 export GM_*；CLI 必须自己找到 %LOCALAPPDATA%\GraphMemory\workspace-v1。
        local = self.root / 'LocalAppData'
        managed = local / 'GraphMemory' / 'workspace-v1'
        managed.mkdir(parents=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith('GM_')}
        env['LOCALAPPDATA'] = str(local)
        proc = subprocess.Popen(
            [str(BIN / ('graph-memory-service' + SUFFIX)), '--data-dir', str(managed)],
            cwd=self.root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=FLAGS)
        try:
            deadline = time.monotonic() + 15
            info = None
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    self.fail(proc.communicate()[1].decode(errors='replace'))
                try:
                    info = json.loads((managed / 'service.json').read_text())
                    break
                except (OSError, ValueError):
                    time.sleep(.05)
            self.assertIsNotNone(info, 'managed service did not advertise itself')
            request = urllib.request.Request(
                info['api_url'] + '/api/v1/projects',
                data=json.dumps({'name': 'managed-default'}).encode(),
                headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(request, timeout=5) as response:
                project = json.load(response)
            today = time.strftime('%Y-%m-%d')
            record = urllib.request.Request(
                info['api_url'] + '/api/v1/memories',
                data=json.dumps({
                    'memory_scope': 'project', 'project_id': project['id'], 'event_id': 'managed-1',
                    'kind': 'work_log', 'title': '在默认库里干活', 'content': 'managed default library',
                    'work_log': {'date': today, 'utc_offset': '+08:00', 'status': 'completed',
                                 'outcome': '在默认库里干活', 'next_steps': []},
                }).encode(),
                headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(record, timeout=5):
                pass
            result = subprocess.run(
                [str(BIN / ('graph-memory-cli' + SUFFIX)), 'board'], cwd=self.root, env=env,
                capture_output=True, text=True, encoding='utf8', errors='replace', timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('managed-default', result.stdout,
                          'the CLI did not discover the default managed library: ' + result.stdout + result.stderr)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.communicate(timeout=5)

    def test_board_prints_the_same_view_the_desktop_shows(self):
        # 终端入口和桌面同源：都读 /api/v1/board，不各自实现一套排序与证据。
        if not shutil.which('git'):
            self.skipTest('git is required for the working-tree evidence')
        project_dir = self.root / 'board-repo'
        project_dir.mkdir()
        env = {**os.environ, 'GIT_AUTHOR_NAME': 'verifier', 'GIT_AUTHOR_EMAIL': 'v@example.invalid',
               'GIT_COMMITTER_NAME': 'verifier', 'GIT_COMMITTER_EMAIL': 'v@example.invalid'}
        for step in (['init', '-q'], ['config', 'user.email', 'v@example.invalid'],
                     ['config', 'user.name', 'verifier']):
            subprocess.run(['git', '-C', str(project_dir), *step], capture_output=True, env=env, timeout=60)
        (project_dir / 'work.txt').write_text('board test', encoding='utf8')
        subprocess.run(['git', '-C', str(project_dir), 'add', '.'], capture_output=True, env=env, timeout=60)
        subprocess.run(['git', '-C', str(project_dir), 'commit', '-qm', 'init'],
                       capture_output=True, env=env, timeout=60)
        project = self.api('/api/v1/projects', {'name': 'board-repo', 'directory': project_dir.as_posix()})['id']
        self.cli('log', '--host', 'claude-code', '--session', 'board-1',
                 '--cwd', str(project_dir), '--outcome', '完成看板终端入口', '--next', '补一条测试')

        code, out, err = self.cli('board')
        self.assertEqual(code, 0, err)
        self.assertIn('看板', out)
        self.assertIn('board-repo', out)
        self.assertIn('上次：完成看板终端入口', out)
        self.assertIn('下一步：补一条测试', out)
        self.assertIn('工作区：', out)

        code, out, err = self.cli('board', '--json')
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertGreaterEqual(payload['total_active'], 1)
        self.assertEqual(payload['items'][0]['project']['id'], project)

    def test_board_is_empty_and_says_what_to_do(self):
        code, out, err = self.cli('board')
        self.assertEqual(code, 0, err)
        self.assertIn('看板为空', out)

    def test_four_host_write_paths_all_attribute_to_the_project(self):
        # Goal criterion ②: four host kinds share one contract. Each path must produce a record
        # whose source names its host and whose project comes from cwd, with zero unattributed.
        shell = shutil.which('pwsh') or shutil.which('powershell')
        if not shell:
            self.skipTest('no PowerShell host available to exercise the hook scripts')
        project_dir = self.root / 'repo'
        project_dir.mkdir()
        project = self.api('/api/v1/projects', {'name': 'Four hosts', 'directory': project_dir.as_posix()})['id']
        hook = ROOT / 'scripts' / 'graph-memory-hook.ps1'
        wrapper = ROOT / 'scripts' / 'graph-memory-log.ps1'
        cli = BIN / ('graph-memory-cli' + SUFFIX)

        # 1) Claude Code: hook payload on stdin.
        payload = json.dumps({'hook_event_name': 'Stop', 'session_id': 'cc-1', 'cwd': str(project_dir)})
        claude = subprocess.run(
            [shell, '-NoProfile', '-File', str(hook), '-CliExe', str(cli), '-Outcome', 'Claude Code 通过 Stop hook 写入'],
            input=payload, text=True, encoding='utf8', errors='replace', capture_output=True, timeout=120, env=self.env)
        self.assertEqual(claude.returncode, 0, claude.stderr)
        # 2) Codex: explicit host parameters, no payload.
        codex = subprocess.run(
            [shell, '-NoProfile', '-File', str(hook), '-CliExe', str(cli), '-HostName', 'codex',
             '-Session', 'cx-1', '-Cwd', str(project_dir), '-Outcome', 'Codex 通过显式参数写入'],
            capture_output=True, text=True, encoding='utf8', errors='replace', timeout=120, env=self.env)
        self.assertEqual(codex.returncode, 0, codex.stderr)
        # 3) DSH: one-line wrapper; host and session come from the environment.
        dsh = subprocess.run(
            [shell, '-NoProfile', '-File', str(wrapper), '-CliExe', str(cli), '-Outcome', 'DSH 通过一行式写入'],
            capture_output=True, text=True, encoding='utf8', errors='replace', timeout=120, cwd=str(project_dir),
            env={**self.env, 'DSH_SESSION_ID': 'dsh-session-1'})
        self.assertEqual(dsh.returncode, 0, dsh.stderr)
        # 4) Any host that can run a command: the CLI itself.
        code, _, err = self.cli('log', '--host', 'shell', '--session', 'sh-1',
                                '--cwd', str(project_dir), '--outcome', '任意 shell 直接调用 CLI')
        self.assertEqual(code, 0, err)

        logs = self.work_logs(project)['memories']
        inbox_id = self.api('/api/v1/projects/inbox', {})['id']
        inbox_logs = self.work_logs(inbox_id)['memories']
        self.assertEqual(
            len(logs), 4,
            f"sources={[l['source'] for l in logs]!r}; inbox={[l['source'] for l in inbox_logs]!r}; "
            f"dsh_rc={dsh.returncode}; dsh_out={dsh.stdout!r}; dsh_err={dsh.stderr!r}")
        self.assertEqual(sorted(l['source'] for l in logs),
                         ['claude-code:cc-1', 'codex:cx-1', 'dsh:dsh-session-1', 'shell:sh-1'])
        self.assertEqual(len(inbox_logs), 0,
                         'a record was filed into the inbox instead of the project')
        self.assertEqual(len({l['work_log']['outcome'] for l in logs}), 4, 'hosts overwrote each other')


if __name__ == '__main__':
    unittest.main()
