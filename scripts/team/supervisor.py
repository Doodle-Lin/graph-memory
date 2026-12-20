"""Windows login supervisor for one explicitly enabled team data directory."""
import argparse
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import subprocess
import sys
import time

import duty
import server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8752)
    args = parser.parse_args()
    server.data = args.data_dir.resolve()
    cache = server.data / "roundtable"
    enabled = cache / "login.enabled"
    if not enabled.is_file():
        return
    owner = duty.lock(cache / "supervisor.lock")
    if not owner:
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[RotatingFileHandler(cache / "supervisor.log", maxBytes=256000,
                                                      backupCount=2, encoding="utf8")])
    python = Path(sys.executable).with_name("python.exe")
    logging.info("Supervisor started")
    failures = 0
    while enabled.is_file():
        try:
            server.ensure_backend()
            # Never replace or kill a running server. The server takes this same
            # lock at startup, so a stale ui.json alone cannot trigger recovery.
            probe = duty.lock(cache / "server.lock")
            if probe:
                probe.close()
                proc = subprocess.Popen([python, "-B", server.__file__, "--data-dir",
                                         server.data, "--port", str(args.port), "--no-browser"],
                                        cwd=Path(__file__).parent, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
                logging.info("Started team server pid=%s", proc.pid)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
                if proc.returncode is not None:
                    raise RuntimeError(f"Server exited during startup ({proc.returncode})")
            failures = 0
        except Exception:
            failures = min(5, failures + 1)
            logging.exception("Recovery failed")
        for _ in range(min(300, 15 * 2 ** failures)):
            if not enabled.is_file():
                break
            time.sleep(1)
    logging.info("Supervisor disabled")


if __name__ == "__main__":
    main()
