"""Configuration tests use an isolated home and fake secrets; no network."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tts

class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.file = self.home / '.config/minimax/.env'
        self.file.parent.mkdir(parents=True)
        for mock in (patch.object(tts.Path, 'home', return_value=self.home),
                     patch.dict(os.environ, {}, clear=True), patch.object(tts.sys, 'platform', 'darwin')):
            mock.start()
            self.addCleanup(mock.stop)
    def write(self, value):
        self.file.write_text(value, encoding='utf-8')
    def test_existing_local_config(self):
        self.write('MINIMAX_API_KEY=local-fake\n')
        self.assertEqual(tts.require_key(), 'local-fake')
    def test_env_wins_without_reading_file(self):
        os.environ['MINIMAX_API_KEY'] = ' env-fake '
        with patch.object(tts.Path, 'read_text', side_effect=AssertionError('must not read')):
            self.assertEqual(tts.require_key(), 'env-fake')
    def test_empty_env_falls_back(self):
        self.write('MINIMAX_API_KEY=fallback\n')
        os.environ['MINIMAX_API_KEY'] = '  '
        self.assertEqual(tts.require_key(), 'fallback')
    def test_quotes_export_comments_bom_crlf(self):
        self.write('\ufeff# comment\nexport MINIMAX_API_KEY = "fake value#literal" # comment\r\n')
        self.assertEqual(tts.require_key(), 'fake value#literal')
    def test_no_shell_expansion(self):
        self.write("MINIMAX_API_KEY='$(echo never-run)${HOME}'\n")
        self.assertEqual(tts.require_key(), '$(echo never-run)${HOME}')
    def test_missing_and_empty(self):
        self.assertIsNone(tts.read_setting('MINIMAX_API_KEY'))
        self.write('MINIMAX_API_KEY=""\n')
        with self.assertRaises(tts.EnvError): tts.require_key()
    def test_api_base_and_allowlist(self):
        self.write('MINIMAX_API_BASE=https://example.invalid\nOTHER=secret\n')
        self.assertEqual(tts.api_base(), 'https://example.invalid')
        self.assertIsNone(tts.read_setting('OTHER'))
    def test_malformed_does_not_leak(self):
        for value in ['"do-not-leak', 'do-not-leak unquoted']:
            self.write('MINIMAX_API_KEY='+value)
            with self.assertRaises(tts.EnvError) as ctx: tts.require_key()
            self.assertNotIn('do-not-leak', str(ctx.exception))
    def test_read_error_does_not_leak(self):
        with patch.object(tts.Path, 'read_text', side_effect=PermissionError('do-not-leak')):
            with self.assertRaises(tts.EnvError) as ctx: tts.require_key()
        self.assertNotIn('do-not-leak', str(ctx.exception))
    def test_windows_registry_precedence(self):
        registry = MagicMock()
        registry.QueryValueEx.return_value = ('registry-fake', 1)
        self.write('MINIMAX_API_KEY=local-fake')
        with patch.object(tts.sys, 'platform', 'win32'), patch.dict(sys.modules, {'winreg':registry}):
            self.assertEqual(tts.require_key(), 'registry-fake')
            os.environ['MINIMAX_API_KEY'] = 'env-fake'
            self.assertEqual(tts.require_key(), 'env-fake')
    def test_windows_registry_missing_falls_back(self):
        registry = MagicMock()
        registry.OpenKey.side_effect = OSError()
        self.write('MINIMAX_API_KEY=local-fake')
        with patch.object(tts.sys, 'platform', 'win32'), patch.dict(sys.modules, {'winreg':registry}):
            self.assertEqual(tts.require_key(), 'local-fake')
    def test_last_assignment_wins(self):
        self.write('MINIMAX_API_KEY=one\nMINIMAX_API_KEY=two\n')
        self.assertEqual(tts.require_key(), 'two')

if __name__ == '__main__': unittest.main()
