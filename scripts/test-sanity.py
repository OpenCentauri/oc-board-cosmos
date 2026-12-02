#!/usr/bin/env python3
"""Run source checks or the complete suite against this build's real inputs."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE_TESTS = (
    'test_ci_sanity',
    'test_build_caching',
    'test_dependency_audit',
    'test_oc_board_config',
    'test_service_packaging',
    'test_oc_board_built.MainFirmwareConfigTests',
    'test_mcu_sim',
    'test_mcu_tmc',
    'test_mcu_loadcell.LoadCellTests.test_exact_payload_cadence_and_partial_status',
    'test_mcu_loadcell.LoadCellTests.test_stop_restart_reset',
    'test_mcu_loadcell.LoadCellTests.test_clock_and_sequence_wrap',
    'test_mcu_loadcell.LoadCellTests.test_sos_configuration_and_probe_associations_only',
    'test_mcu_loadcell.LoadCellTests.test_invalid_parameters',
    'test_mcu_protocol.BoardContractTests',
    'test_cosmos_addons.CosmosAddonTests.test_recipe_pin_extraction_finds_recipes_data',
    'test_cosmos_addons.CosmosAddonTests.test_build_inside_addons_and_versions_are_integrated',
    'test_cosmos_addons.CosmosAddonTests.test_generated_package_metadata_and_paths',
    'test_cosmos_addons.CosmosAddonTests.test_packaging_fingerprint_invalidates_unchanged_cosmos',
)


def run_suite(suite):
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.skipped:
        print('Sanity gate failed: skipped tests are not allowed.', file=sys.stderr)
    return int(not result.wasSuccessful() or bool(result.skipped) or result.testsRun == 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('source', 'built'))
    stage = parser.parse_args().stage
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT / 'tests'))
    loader = unittest.TestLoader()
    if stage == 'source':
        return run_suite(loader.loadTestsFromNames(SOURCE_TESTS))

    packages = list((ROOT / 'out').glob('cosmos-klipper_*.deb'))
    if len(packages) != 1:
        parser.error(f'expected one freshly built cosmos-klipper DEB, got {packages}')
    cosmos = Path(os.environ.get('COSMOS_ROOT', '/cosmos/meta-opencentauri'))
    kalico = Path(os.environ.get('KALICO_ROOT', '/upstream/kalico'))
    for required in (
        ROOT / 'files/centauri-carbon-1-ocboard/config.main',
        kalico / 'klippy/msgproto.py',
    ):
        if not required.is_file():
            parser.error(f'required build input missing: {required}')

    with tempfile.TemporaryDirectory(prefix='cosmos-ci-dicts-') as temporary:
        subprocess.run(['dpkg-deb', '-x', str(packages[0]), temporary], check=True)
        dictionaries = Path(temporary) / 'usr/share/kalico-mcu-sim/dicts'
        for board in ('main', 'hotend', 'bed', 'canvas'):
            if not (dictionaries / f'{board}.dict').is_file():
                parser.error(f'missing built dictionary: {board}')
        os.environ.update({
            'OC_BOARD_DEB_DIR': str(ROOT / 'out'),
            'COSMOS_ROOT': str(cosmos),
            'KALICO_ROOT': str(kalico),
            'KALICO_MSGPROTO': str(kalico / 'klippy/msgproto.py'),
            'KALICO_SIM_DICT_DIR': str(dictionaries),
        })
        return run_suite(loader.discover(str(ROOT / 'tests')))


if __name__ == '__main__':
    raise SystemExit(main())
