"""Exercise login, duplicate startup and crash recovery in a private workspace."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import urllib.request

suite = runpy.run_path(str(Path(__file__).with_name("verify-team.py")))


def exercise(root):
    cache = root / "roundtable"
    cache.mkdir()
    flag = cache / "login.enabled"
    cmd = [Path(sys.executable).with_name("pythonw.exe"), "-B", suite["TEAM"] / "supervisor.py",
           "--data-dir", root, "--port", "0"]
    assert subprocess.run(cmd, timeout=15).returncode == 0 and not (cache/"ui.json").exists()
    flag.touch()
    watcher = subprocess.Popen(cmd)
    handles = {}

    def ready(old_ui=None, old_backend=None):
        import _winapi
        for _ in range(65):
            try:
                ui = json.loads((cache/"ui.json").read_text("utf8"))
                backend = json.loads((root/"service.json").read_text("utf8"))
                assert Path(backend["data_dir"]).samefile(root)
                for pid in (ui["pid"], backend["pid"]):
                    if pid not in handles:
                        handles[pid] = _winapi.OpenProcess(1, False, pid)
                if ui["pid"] != old_ui and backend["pid"] != old_backend:
                    with urllib.request.urlopen(ui["url"]+"api/service",timeout=3) as r:
                        if json.load(r)["instance_id"] == backend["instance_id"]:
                            return ui["pid"], backend["pid"]
            except (OSError, ValueError):
                pass
            time.sleep(1)
        raise AssertionError((cache/"supervisor.log").read_text("utf8"))

    import _winapi
    try:
        ui, backend = ready()
        assert subprocess.run(cmd, timeout=15).returncode == 0
        assert ready() == (ui, backend)
        print("PASS login and single instance", flush=True)
        _winapi.TerminateProcess(handles[ui], 1)
        new_ui, same_backend = ready(old_ui=ui)
        assert same_backend == backend
        print("PASS UI recovery", flush=True)
        _winapi.TerminateProcess(handles[backend], 1)
        assert ready(old_backend=backend)[0] == new_ui
        print("PASS backend recovery", flush=True)
    finally:
        flag.unlink(missing_ok=True)
        watcher.wait(timeout=40)
        for handle in handles.values():
            try:
                _winapi.TerminateProcess(handle, 0)
            except OSError:
                pass
            _winapi.CloseHandle(handle)
        time.sleep(2)
    assert watcher.returncode == 0
    print("PASS disable")


with tempfile.TemporaryDirectory(prefix="gm login ") as folder:
    exercise(Path(folder))
