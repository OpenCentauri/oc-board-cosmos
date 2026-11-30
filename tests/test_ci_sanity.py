import importlib.util
import io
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


if __name__ == '__main__':
    unittest.main()
