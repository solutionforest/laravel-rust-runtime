"""Smoke-test worker-only startup against a built supervisor."""

import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest
import zipfile


class WorkerOnlyTest(unittest.TestCase):
    def test_headless_launch_with_and_without_migrations(self):
        binary = Path(os.environ.get("SUPERVISOR_BIN", "target/debug/laravel-runtime-supervisor")).resolve()

        for migrate in (False, True):
            with self.subTest(migrate=migrate):
                with tempfile.TemporaryDirectory(prefix="laravel-worker-") as directory, socket.socket() as listener:
                    root = Path(directory)
                    listener.bind(("127.0.0.1", 0))
                    listener.listen()
                    bundle = root / "app.zip"
                    with zipfile.ZipFile(bundle, "w") as archive:
                        for name in ("artisan", "bootstrap/app.php", "vendor/autoload.php"):
                            archive.writestr(name, "")

                    php = root / "php"
                    php.write_text(
                        '#!/bin/sh\nprintf "%s\\n" "$2" >> "$ARTISAN_CALLS"\n'
                        'if [ "$2" = "queue:work" ]; then exec sleep 60; fi\n'
                    )
                    php.chmod(0o700)
                    calls = root / "calls"
                    env_file = root / "app.env"
                    env_file.touch()
                    env = dict(
                        os.environ,
                        APP_ZIP=str(bundle),
                        APP_ENV_FILE=str(env_file),
                        PHP_BIN=str(php),
                        STATE_DIR=str(root / "state"),
                        ARTISAN_CALLS=str(calls),
                        HTTP_LISTEN=f"127.0.0.1:{listener.getsockname()[1]}",
                        WEB_WORKERS="0",
                        QUEUE_WORKERS="1",
                        QUEUE_POOLS="",
                        SCHEDULE_ENABLED="true",
                    )
                    env.pop("RUN_MIGRATIONS", None)
                    if migrate:
                        env["RUN_MIGRATIONS"] = "true"

                    log_path = root / "supervisor.log"
                    with log_path.open("wb") as log:
                        process = subprocess.Popen([binary], env=env, stdout=log, stderr=subprocess.STDOUT)
                        try:
                            deadline = time.monotonic() + 10
                            while time.monotonic() < deadline and process.poll() is None:
                                seen = calls.read_text().splitlines() if calls.exists() else []
                                if {"queue:work", "schedule:run"} <= set(seen):
                                    break
                                time.sleep(0.05)
                            else:
                                self.fail(log_path.read_text())
                            self.assertEqual("migrate" in seen, migrate)
                            self.assertFalse((root / "state/runtime/web.sock").exists())
                            self.assertIn("web: disabled", log_path.read_text())
                        finally:
                            if process.poll() is None:
                                process.terminate()
                                try:
                                    process.wait(timeout=8)
                                except subprocess.TimeoutExpired:
                                    process.kill()
                                    process.wait(timeout=5)
                        self.assertEqual(process.returncode, 0, log_path.read_text())


if __name__ == "__main__":
    unittest.main()
