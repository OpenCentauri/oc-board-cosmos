import importlib.util
import io
import os
import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load_sanity():
    spec = importlib.util.spec_from_file_location(
        'ci_sanity', ROOT / 'scripts/test-sanity.py'
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CiSanityTests(unittest.TestCase):
    def test_success_failure_skip_and_empty_suite_exit_status(self):
        sanity = load_sanity()

        def success():
            pass

        def failure():
            raise AssertionError('intentional orchestration test')

        def skipped():
            raise unittest.SkipTest('missing build input')

        for function, expected in ((success, 0), (failure, 1), (skipped, 1)):
            with self.subTest(outcome=function.__name__):
                suite = unittest.TestSuite([unittest.FunctionTestCase(function)])
                with patch('sys.stderr', new_callable=io.StringIO):
                    self.assertEqual(sanity.run_suite(suite), expected)
        with patch('sys.stderr', new_callable=io.StringIO):
            self.assertEqual(sanity.run_suite(unittest.TestSuite()), 1)

    def test_lifecycle_refuses_without_disposable_container_opt_in(self):
        with tempfile.TemporaryDirectory() as temporary:
            fake_find = Path(temporary) / 'find'
            fake_find.write_text('#!/bin/sh\nexit 91\n')
            fake_find.chmod(0o755)
            env = os.environ.copy()
            env.pop('COSMOS_TEST_CONTAINER', None)
            env['PATH'] = temporary + os.pathsep + env['PATH']
            result = subprocess.run(
                ['bash', str(ROOT / 'tests/test-cosmos-config-container.sh')],
                env=env, capture_output=True, text=True, timeout=10,
            )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('requires a disposable Docker test container', result.stderr)


if __name__ == '__main__':
    unittest.main()
