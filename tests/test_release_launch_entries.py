"""Inspect actual launcher download entries: the EXE is the only one."""
import importlib.util
import io
from pathlib import Path
import unittest
import os
import tempfile
import textwrap
from types import SimpleNamespace
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('launch_entry_verifier', ROOT/'tools/verify_launch_entries.py')
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


class LaunchEntryTests(unittest.TestCase):
    def test_download_workflow_checks_actual_root_files_including_the_executable(self):
        workflow = (ROOT / '.github/workflows/build-launcher.yml').read_text(encoding='utf-8')
        self.assertIn('verify_current_archive(archive)', workflow)
        start = workflow.index('          payload, fake0922 = sys.argv[1:3]')
        end = workflow.index("          archive_path = os.path.join(payload, 'client', '0.9.22.zip')", start)
        snippet = textwrap.dedent(workflow[start:end])
        for extra in ('START_DIAGNOSTIC_TEST.bat', 'unexpected-test.bat'):
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as directory:
                app = Path(directory)
                (app / '_internal').mkdir()
                (app / verifier.NORMAL_ENTRY).write_bytes(b'validated launcher')
                context = dict(io=io, os=os, zipfile=zipfile,
                               sys=SimpleNamespace(argv=['check', str(app / '_internal'), 'fake0922']),
                               verify_current_archive=verifier.verify_current_archive)
                with mock.patch('builtins.print'):
                    exec(compile(snippet, '<downloaded-root-check>', 'exec'), context)
                    (app / extra).write_bytes(b'development entry')
                    with self.assertRaisesRegex(ValueError, 'only the normal launch entry'):
                        exec(compile(snippet, '<downloaded-root-check>', 'exec'), context)

    def test_current_release_ships_only_the_launcher_executable(self):
        def archive(*names):
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, 'w') as output:
                for name in names:
                    output.writestr(name, b'entry')
            stream.seek(0)
            return zipfile.ZipFile(stream)

        nested = '_internal/tools/helper.exe'
        with archive(verifier.NORMAL_ENTRY, nested, 'README.txt') as current:
            self.assertEqual((verifier.NORMAL_ENTRY,),
                             verifier.verify_current_archive(current))
        for names in ((verifier.NORMAL_ENTRY, 'START_DIAGNOSTIC_TEST.bat'),
                      (verifier.NORMAL_ENTRY, 'EXTRA.cmd'),
                      (verifier.NORMAL_ENTRY, 'EXTRA.ps1'),
                      ('other.exe',), ()):
            with self.subTest(names=names), archive(*names) as release:
                with self.assertRaisesRegex(ValueError, 'only the normal launch entry'):
                    verifier.verify_current_archive(release)
