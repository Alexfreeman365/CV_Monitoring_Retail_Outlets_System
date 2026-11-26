"""Integration tests; PHP_BIN may point to a PHP 8.1+ CLI executable."""
import ast
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'beget_cleaner' / 'hiFTPCleaner.php'
PHP = os.environ.get('PHP_BIN') or shutil.which('php')


def original_functions():
    # Execute actual date functions from the existing module without its GUI,
    # FTP, pickle or Windows startup side effects. This is the comparison oracle.
    namespace = {'datetime': datetime, 'timedelta': timedelta}
    for file, names in [
        (ROOT / '02_hiFTPCleaner_v4.py', {'get_dt_window_range', 'get_cams_out_days_dict'}),
        (ROOT / 'utils' / 'funcs_FTP_access_cams_media_structure.py', {'get_dt_last_day'}),
    ]:
        tree = ast.parse(file.read_text(encoding='utf-8-sig'))
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(file), 'exec'), namespace)
    return namespace


class CleanerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not PHP:
            raise RuntimeError('PHP 8.1+ required: set PHP_BIN or add php to PATH')
        cls.original = original_functions()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='hiftp-test-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def project(self, name='project', days=None, window=3, media_dir='cameras'):
        project = self.root / name
        project.mkdir(exist_ok=True)
        (project / 'cleaner.json').write_text(json.dumps({
            'enabled': True, 'keep_days': window, 'media_dir': media_dir,
        }), encoding='utf-8')
        (project / media_dir).mkdir(exist_ok=True)
        for camera, dates in (days or {}).items():
            (project / media_dir / camera).mkdir(exist_ok=True)
            for date in dates:
                for folder in ('images', 'record'):
                    path = project / media_dir / camera / date / folder / 'sample.dat'
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b'test media')
        return project

    def run_cleaner(self, project=None, apply=False, root=False, success=True):
        args = [PHP, str(SCRIPT), '--projects-root' if root else '--project', str(project or self.root)]
        if apply:
            args.append('--apply')
        result = subprocess.run(args, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0 if success else 1, result.stdout + result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_dates_match_original_module(self):
        rng = random.Random(721)
        cases = [({'a': ['20260918', '20260920'], 'b': ['20260901']}, 3),
                 ({'a': ['2024-02-28', '2024-02-29', '2024-03-01']}, 2),
                 ({'a': ['20250920'], 'b': ['20300101']}, 14),
                 ({'a': ['20251231', '20260101']}, 1)]
        for _ in range(20):
            dates = {}
            for camera in ('a', 'b', 'c'):
                fmt = '%Y%m%d' if rng.randrange(2) else '%Y-%m-%d'
                dates[camera] = [(datetime(2026, 9, 20) - timedelta(days=d)).strftime(fmt)
                                 for d in rng.sample(range(200), 8)]
            cases.append((dates, rng.randint(1, 80)))
        for index, (dates, window) in enumerate(cases):
            with self.subTest(index=index):
                project = self.project(str(index), dates, window)
                cams = {camera: ([d.replace('-', '') for d in values], '-' if '-' in values[0] else '')
                        for camera, values in dates.items()}
                last = self.original['get_dt_last_day'](cams)
                expected = self.original['get_cams_out_days_dict'](
                    cams, self.original['get_dt_window_range'](last, window))
                expected_pairs = {(camera, day) for camera, (days, _) in expected.items() for day in days}
                events = self.run_cleaner(project)
                actual = {(Path(e['path']).parent.name, e['date'].replace('-', ''))
                          for e in events if e['event'] == 'day'}
                self.assertEqual(actual, expected_pairs)

    def test_dry_run_apply_and_repeat(self):
        project = self.project(days={'a': ['20260901', '20260918', '20260920']})
        before = {p.relative_to(project): p.read_bytes() for p in project.rglob('sample.dat')}
        self.run_cleaner(project)
        self.assertEqual(before, {p.relative_to(project): p.read_bytes() for p in project.rglob('sample.dat')})
        self.run_cleaner(project, apply=True)
        self.assertFalse((project / 'cameras/a/20260901').exists())
        self.assertTrue((project / 'cameras/a/20260918/images/sample.dat').exists())
        events = self.run_cleaner(project, apply=True)
        self.assertEqual(events[-1]['deleted_files'], 0)

    def test_projects_have_independent_dates(self):
        old = self.project('old', {'a': ['20200101']})
        self.project('new', {'a': ['20260920']})
        self.run_cleaner(root=True, apply=True)
        self.assertTrue((old / 'cameras/a/20200101/images/sample.dat').exists())

    def test_explicit_cameras_exclude_other_dates_and_files(self):
        project = self.project(days={'a': ['20260901', '20260920'], 'other': ['20200101', '20990101']})
        config_path = project / 'cleaner.json'
        config = json.loads(config_path.read_text()) | {'cameras': ['a']}
        config_path.write_text(json.dumps(config))
        events = self.run_cleaner(project, apply=True)
        self.assertEqual(next(e['latest'] for e in events if e['event'] == 'window'), '2026-09-20')
        self.assertFalse((project / 'cameras/a/20260901').exists())
        self.assertTrue((project / 'cameras/a/20260920/images/sample.dat').exists())
        for date in ('20200101', '20990101'):
            self.assertTrue((project / 'cameras/other' / date / 'images/sample.dat').exists())

    def test_invalid_camera_selection_never_falls_back_to_all(self):
        project = self.project(days={'a': ['20260901', '20260920']})
        config_path = project / 'cleaner.json'
        config = json.loads(config_path.read_text())
        for cameras in ([], None, 'a', ['a', 'a'], ['missing'], ['..'], ['a/..'], ['.cache'], [True]):
            with self.subTest(cameras=cameras):
                config_path.write_text(json.dumps(config | {'cameras': cameras}))
                self.run_cleaner(project, apply=True, success=False)
                self.assertTrue((project / 'cameras/a/20260901/images/sample.dat').exists())

    def test_cameras_next_to_config_and_empty_camera_removal(self):
        project = self.project(days={'old': ['20260901'], 'current': ['20260920']}, media_dir='.')
        self.run_cleaner(project, apply=True)
        self.assertFalse((project / 'old').exists())
        self.assertTrue((project / 'current/20260920/images/sample.dat').exists())
        self.assertTrue((project / 'cleaner.json').exists())

    def test_nested_media_path_and_trailing_separator(self):
        project = self.project(days={'a': ['20260901', '20260920']})
        (project / 'usb').mkdir()
        (project / 'cameras').rename(project / 'usb/cameras')
        (project / 'cleaner.json').write_text(json.dumps({
            'enabled': True, 'keep_days': 3, 'media_dir': 'usb/cameras',
        }))
        self.run_cleaner(str(project) + os.sep, apply=True)
        self.assertFalse((project / 'usb/cameras/a/20260901').exists())
        self.assertTrue((project / 'usb/cameras/a/20260920/images/sample.dat').exists())

    def test_empty_camera_and_cache(self):
        project = self.project(days={'a': ['20260920'], 'empty': [], '.cache': ['20990101']})
        events = self.run_cleaner(project, apply=True)
        self.assertEqual(next(e['latest'] for e in events if e['event'] == 'window'), '2026-09-20')
        self.assertTrue((project / 'cameras/.cache/20990101/images/sample.dat').exists())

    def test_other_day_subfolders_match_original(self):
        project = self.project(days={'a': ['20260901', '20260920']})
        extra = project / 'cameras/a/20260901/alarm/event.dat'
        extra.parent.mkdir()
        extra.write_bytes(b'event')
        self.run_cleaner(project, apply=True)
        self.assertFalse(extra.exists())
        self.assertTrue(extra.parent.is_dir())  # Original removes only images/record.
        self.assertFalse((extra.parent.parent / 'images').exists())

    def test_invalid_config_and_disabled(self):
        project = self.project(days={'a': ['20260901', '20260920']})
        config_path = project / 'cleaner.json'
        original = json.loads(config_path.read_text())
        for bad in [0, -1, '3', True, 1.5]:
            config_path.write_text(json.dumps(original | {'keep_days': bad}))
            self.run_cleaner(project, apply=True, success=False)
        config_path.write_text(json.dumps(original | {'enabled': False}))
        self.assertEqual(self.run_cleaner(project, apply=True)[0]['event'], 'disabled')
        self.assertTrue((project / 'cameras/a/20260901/images/sample.dat').exists())

    def test_invalid_date_aborts_before_deletion(self):
        project = self.project(days={'a': ['20260901', '20260920'], 'z': ['20260230']})
        self.run_cleaner(project, apply=True, success=False)
        self.assertTrue((project / 'cameras/a/20260901/images/sample.dat').exists())

    def test_nested_directory_aborts_before_deletion(self):
        project = self.project(days={'a': ['20260901', '20260920']})
        (project / 'cameras/a/20260901/record/nested').mkdir()
        self.run_cleaner(project, apply=True, success=False)
        self.assertTrue((project / 'cameras/a/20260901/images/sample.dat').exists())

    def test_media_root_cannot_escape(self):
        project = self.project(days={'a': ['20260901', '20260920']})
        (project / 'cleaner.json').write_text(json.dumps({'enabled': True, 'keep_days': 3, 'media_dir': '../'}))
        self.run_cleaner(project, apply=True, success=False)

    def test_symlink_is_rejected(self):
        project = self.project(days={'a': ['20260901', '20260920']})
        target = self.root / 'outside'
        target.mkdir()
        marker = target / 'keep.dat'
        marker.write_bytes(b'keep')
        try:
            (project / 'cameras/a/20260901/images/link').symlink_to(target, target_is_directory=True)
        except OSError as error:
            self.skipTest(f'Symlink creation unavailable: {error}')
        self.run_cleaner(project, apply=True, success=False)
        self.assertEqual(marker.read_bytes(), b'keep')

    def test_error_in_one_project_does_not_stop_others(self):
        broken = self.project('broken', {'a': ['20260230']})
        good = self.project('good', {'a': ['20260901', '20260920']})
        self.run_cleaner(root=True, apply=True, success=False)
        self.assertTrue((broken / 'cameras/a/20260230/images/sample.dat').exists())
        self.assertFalse((good / 'cameras/a/20260901').exists())

    def test_lock_skips_overlapping_run(self):
        project = self.project(days={'a': ['20260901', '20260920']})
        code = '$f=fopen($argv[1],"c");flock($f,LOCK_EX);echo "ready\\n";fflush(STDOUT);fgets(STDIN);'
        holder = subprocess.Popen([PHP, '-r', code, str(project / '.hiFTPCleaner.lock')],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), 'ready')
            self.assertEqual(self.run_cleaner(project, apply=True)[0]['event'], 'locked')
            self.assertTrue((project / 'cameras/a/20260901/images/sample.dat').exists())
        finally:
            holder.communicate('\n', timeout=10)


if __name__ == '__main__':
    unittest.main()
