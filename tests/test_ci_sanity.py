import ast
import hashlib
import pathlib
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

    def test_source_and_built_checks_are_required_in_the_real_pipeline(self):
        workflow = (ROOT / '.github/workflows/apt-trixie-arm64.yml').read_text()
        source = workflow.index('name: Source sanity checks')
        selection = workflow.index('name: Select eligible Cosmos revision')
        self.assertLess(source, selection)
        block = workflow[source:workflow.index('      - ', source)]
        self.assertIn('python3 scripts/test-sanity.py source', block)
        self.assertNotIn('if:', block)
        self.assertNotIn('continue-on-error', block)
        inside = (ROOT / 'scripts/build-inside.sh').read_text()
        self.assertIn('python3 /src/scripts/test-sanity.py built', inside)
        self.assertIn('python3 /src/tests/audit-service-debs.py', inside)
        self.assertLess(
            inside.index('python3 /src/scripts/test-sanity.py built'),
            inside.index('python3 /src/tests/audit-service-debs.py'),
        )
        self.assertNotIn('python3 -m unittest tests.test_oc_board_built', inside)

    def test_pages_retries_deployment_without_reuploading_or_hiding_failure(self):
        workflow = (ROOT / '.github/workflows/pages.yml').read_text()
        blocks = {
            block.splitlines()[0]: block
            for block in workflow.split('      - name: ')[1:]
        }
        deploy = blocks['Deploy GitHub Pages']
        wait = blocks['Wait for Pages artifact visibility before retrying']
        retry = blocks['Retry GitHub Pages deployment']
        action = 'uses: actions/deploy-pages@v5.0.1'
        condition = "if: steps.deployment.outcome == 'failure'"
        self.assertIn('id: deployment\n', deploy)
        self.assertIn('continue-on-error: true', deploy)
        self.assertIn(action, deploy)
        self.assertIn(condition, wait)
        self.assertIn('run: sleep 60', wait)
        self.assertIn(condition, retry)
        self.assertIn('id: deployment_retry\n', retry)
        self.assertIn(action, retry)
        self.assertNotIn('continue-on-error', retry)
        self.assertEqual(workflow.count('uses: actions/upload-pages-artifact@'), 1)
        self.assertLess(workflow.index(deploy), workflow.index(wait))
        self.assertLess(workflow.index(wait), workflow.index(retry))
        self.assertIn(
            'url: ${{ steps.deployment.outputs.page_url || '
            'steps.deployment_retry.outputs.page_url }}', workflow,
        )

    def test_fingerprint_includes_test_inputs_but_not_bytecode(self):
        path = ROOT / 'scripts/select-channel.py'
        tree = ast.parse(path.read_text())
        function = next(
            item for item in tree.body
            if isinstance(item, ast.FunctionDef) and item.name == 'packaging_fingerprint'
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'scripts').mkdir()
            (root / 'tests/fixtures').mkdir(parents=True)
            namespace = {
                '__file__': str(root / 'scripts/select-channel.py'),
                'hashlib': hashlib, 'pathlib': pathlib,
            }
            exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), 'exec'), namespace)
            fingerprint = namespace['packaging_fingerprint']
            for relative in (
                'scripts/test-sanity.py', 'tests/test_ci_sanity.py',
                'tests/test-cosmos-config-container.sh', 'tests/fixtures/input.json',
            ):
                candidate = root / relative
                before = fingerprint()
                candidate.write_text('first\n')
                first = fingerprint()
                candidate.write_text('second\n')
                self.assertNotEqual(before, first, relative)
                self.assertNotEqual(first, fingerprint(), relative)
            before = fingerprint()
            (root / 'tests/ignored.pyc').write_bytes(b'bytecode')
            self.assertEqual(before, fingerprint())


if __name__ == '__main__':
    unittest.main()
