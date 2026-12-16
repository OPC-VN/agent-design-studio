"""Station Contract v2 checks through the plugin's command line."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RESOLVER = ROOT / 'scripts/station_resolve.py'
REF_RESOLVER = ROOT / '.tmp/SPR-212/ref/ws_resolve.py'
MANIFEST_NAME = 'workspace.station.json'
REPO_KEY = 'agent-design-studio'
STATION_ENV = 'WS_AGENT_DESIGN_STUDIO'
AREA_ID = 'design_workspace'
SLOTS = {'brand_tokens': 'tokens', 'specs': 'specs', 'exports': 'exports', 'state': '.station'}
TEMPLATE_SHA256 = 'edaa388e7debc5f1cc78cc7bf3f28b84e46032aefb71f1abaf7e471dd5c200fe'


def write_json(path, data):
    path.write_text(json.dumps(data), encoding='utf-8')


class StationContractTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.scratch = Path(temporary.name).resolve()
        self.repo = self.scratch / 'checkout'
        (self.repo / 'scripts').mkdir(parents=True)
        (self.repo / '.git').mkdir()
        self.resolver = self.repo / 'scripts/station_resolve.py'
        shutil.copyfile(RESOLVER, self.resolver)
        self.manifest_path = self.repo / MANIFEST_NAME
        shutil.copyfile(ROOT / MANIFEST_NAME, self.manifest_path)
        self.manifest = json.loads(self.manifest_path.read_text(encoding='utf-8'))
        self.env = {
            name: os.environ[name]
            for name in ('SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR')
            if name in os.environ
        }
        self.env.update(PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')

    def run_resolver(self, *args):
        return subprocess.run(
            [sys.executable, '-B', str(self.resolver), *args],
            cwd=self.repo, env=self.env, capture_output=True, encoding='utf-8', timeout=90,
        )

    def assert_path(self, result, expected):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertTrue(expected.is_absolute())
        self.assertEqual(result.stdout.splitlines(), [str(expected)])

    def test_manifest_identity_and_scaffold(self):
        self.assertEqual(self.manifest, {
            'version': 2, 'repo_key': REPO_KEY, 'station_env': STATION_ENV,
            'area_id': AREA_ID, 'station_kind': 'studio', 'slots': SLOTS,
            'standalone_scaffold': list(SLOTS.values()),
        })

    def test_standalone(self):
        station = self.repo / 'workspaces'
        self.assert_path(self.run_resolver('root'), station)
        self.assertFalse(station.exists())
        self.assert_path(self.run_resolver('init'), station)
        for slot, relative in SLOTS.items():
            with self.subTest(slot=slot):
                target = station / relative
                self.assertTrue(target.is_dir())
                self.assert_path(self.run_resolver('slot', slot), target)

    def test_integrated(self):
        framework = self.scratch / 'framework'
        workspaces = self.scratch / 'mapped workspaces'
        library = framework / 'system/operations/lib'
        registry = framework / 'system/registry'
        library.mkdir(parents=True)
        registry.mkdir()
        relative = f'_STUDIOS/{REPO_KEY}'
        write_json(registry / 'workspaces.json', {
            'version': 3,
            'departments': [{'code': '00', 'name': 'TEST', 'groups': {'99': 'MEETINGS'}}],
            'studios_extra': [REPO_KEY],
            'station_areas': {REPO_KEY: AREA_ID},
        })
        write_json(registry / 'paths.json', {
            'areas': [{'id': AREA_ID, 'area': 'workspaces', 'rel_path': f'workspaces/{relative}'}],
        })
        if REF_RESOLVER.is_file():
            # The sprint reference includes the real resolver. Supply its registry loader locally.
            shutil.copyfile(REF_RESOLVER, library / 'ws_resolve.py')
            (library / 'opcos_paths.py').write_text(
                'import json\nfrom pathlib import Path\n'
                'def load_paths(env=None):\n'
                '    path = Path(__file__).resolve().parents[2] / "registry/paths.json"\n'
                '    return json.loads(path.read_text(encoding="utf-8"))\n',
                encoding='utf-8',
            )
        else:
            # A regular plugin checkout exercises the same CLI boundary without OpcOS installed.
            (library / 'ws_resolve.py').write_text(
                'import json, os, sys\nfrom pathlib import Path\n'
                'command, repo, *args = sys.argv[1:]\n'
                'assert args[-2] == "--manifest"\n'
                'def read(path):\n'
                '    return json.loads(path.read_text(encoding="utf-8"))\n'
                'manifest = read(Path(args[-1]))\n'
                'registry = Path(__file__).resolve().parents[2] / "registry"\n'
                'area_id = read(registry / "workspaces.json")["station_areas"][repo]\n'
                'assert area_id == manifest["area_id"] and repo == manifest["repo_key"]\n'
                'area, = read(registry / "paths.json")["areas"]\n'
                'assert area["id"] == area_id\n'
                'station = Path(os.environ["OPCOS_WORKSPACES"]) / area["rel_path"].split("/", 1)[1]\n'
                'if command == "slot":\n'
                '    slot, mode = args[:-2]\n'
                '    assert mode == "--path-only"\n'
                '    print(station / manifest["slots"][slot])\n'
                'else:\n'
                '    assert command == "station" and len(args) == 2\n'
                '    print(station)\n',
                encoding='utf-8',
            )
        self.env.update(OPCOS_ROOT=str(framework), OPCOS_WORKSPACES=str(workspaces))
        station = workspaces / relative
        self.assert_path(self.run_resolver('root'), station)
        self.assertFalse(station.exists())
        for slot, subdir in SLOTS.items():
            with self.subTest(slot=slot):
                target = station / subdir
                self.assert_path(self.run_resolver('slot', slot, '--ensure'), target)
                self.assertTrue(target.is_dir())
                self.assert_path(self.run_resolver('slot', slot), target)
        self.assertFalse((self.repo / 'workspaces').exists())

    def test_bad_manifests(self):
        missing_slots = dict(self.manifest)
        del missing_slots['slots']
        mutations = {
            'missing slots': missing_slots,
            'absolute slot': {**self.manifest, 'slots': {'specs': self.scratch.as_posix()}},
            'parent in slot': {**self.manifest, 'slots': {'specs': '../elsewhere'}},
            'version 3': {**self.manifest, 'version': 3},
            'unknown key': {**self.manifest, 'unknown': True},
            'wrong station_env': {**self.manifest, 'station_env': 'WS_OTHER_STUDIO'},
        }
        for case, manifest in mutations.items():
            with self.subTest(case=case):
                write_json(self.manifest_path, manifest)
                result = self.run_resolver('slot', 'specs', '--ensure')
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, '')
                self.assertIn('WS_BAD_MANIFEST', result.stderr)
        self.assertFalse((self.repo / 'workspaces').exists())

    def test_station_override(self):
        station = self.scratch / 'custom station'
        target = station / SLOTS['exports']
        target.mkdir(parents=True)
        self.env[STATION_ENV] = str(station)
        self.assert_path(self.run_resolver('slot', 'exports'), target)
        self.assertFalse((self.repo / 'workspaces').exists())

    def test_template_hash(self):
        data = RESOLVER.read_bytes()
        self.assertNotIn(b'\r', data)
        self.assertEqual(hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest(), TEMPLATE_SHA256)
