"""Prevent accidental inclusion of local state in a public export."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import export_release


class PublicExportTests(unittest.TestCase):
    def test_reviewed_files_are_allowed(self):
        files = export_release.read_allowlist('config/public_release_files.txt', public=True)
        self.assertIn('config/public_judges.example.yaml', files)
        self.assertIn('config/sources.example.yaml', files)
        self.assertIn('data/review-catalog.json', files)

    def test_local_inputs_are_rejected_even_with_an_allowlist_entry(self):
        for path in (
            'config/judges.yaml', 'config/public_judges.yaml', 'config/sources.yaml',
            '.env', '.env.production', 'data/raw/posts.jsonl',
            'data/judgments/model.jsonl', 'data/review/private.csv',
            'data/analysis_cases/cases.sqlite3', '.ollama/models/manifest',
        ):
            with self.subTest(path=path):
                with self.assertRaisesRegex(ValueError, '로컬 또는 운영 파일'):
                    export_release.source_bytes(path, public=True)

    def test_public_export_rejects_symlink_to_local_file(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.env').write_text('EXAMPLE=value\n')
            try:
                (root / 'alias.txt').symlink_to('.env')
            except (OSError, NotImplementedError):
                self.skipTest('This environment does not allow symbolic links')
            with patch.object(export_release, 'ROOT', root):
                with self.assertRaisesRegex(ValueError, '경로가 로컬 또는 운영 파일'):
                    export_release.source_bytes('alias.txt', public=True)


if __name__ == '__main__':
    unittest.main()
