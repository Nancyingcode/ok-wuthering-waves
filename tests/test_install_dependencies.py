import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import call, patch


SCRIPT = Path(__file__).resolve().parents[1] / '.github/scripts/install_dependencies.py'
spec = importlib.util.spec_from_file_location('install_dependencies', SCRIPT)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class TestInstallDependencies(unittest.TestCase):
    def setUp(self):
        self.run = self.enterContext(patch.object(installer.subprocess, 'run'))
        self.sleep = self.enterContext(patch.object(installer.time, 'sleep'))
        pip = [sys.executable, '-m', 'pip', 'install']
        packages = ['-r', 'requirements.txt', '.[dev]']
        self.initial = call(pip + packages)
        self.retry = call(pip + ['--no-cache-dir'] + packages)

    def test_success_uses_the_existing_cache_and_single_resolution(self):
        self.run.return_value = subprocess.CompletedProcess([], 0)
        self.assertEqual(installer.main(), 0)
        self.assertEqual(self.run.call_args_list, [self.initial])
        self.sleep.assert_not_called()

    def test_transient_failure_retries_uncached_and_stops_on_success(self):
        self.run.side_effect = [subprocess.CompletedProcess([], code) for code in (1, 0)]
        self.assertEqual(installer.main(), 0)
        self.assertEqual(self.run.call_args_list, [self.initial, self.retry])
        self.sleep.assert_called_once_with(30)

    def test_persistent_failure_returns_last_error_without_another_delay(self):
        self.run.side_effect = [subprocess.CompletedProcess([], code) for code in (1, 2, 7)]
        self.assertEqual(installer.main(), 7)
        self.assertEqual(self.run.call_args_list, [self.initial, self.retry, self.retry])
        self.assertEqual(self.sleep.call_args_list, [call(30), call(30)])


if __name__ == '__main__':
    unittest.main()
