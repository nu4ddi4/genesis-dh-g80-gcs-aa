import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ENTRY = (ROOT / 'installer/AppUpgrade').read_text()
INSTALL = (ROOT / 'installer/install_gcs_v1.sh').read_text()
SOURCE = ENTRY.split("<<'DH_PROGRESS_PY'\n", 1)[1].split('\nDH_PROGRESS_PY', 1)[0]
SCOPE = {'__name__': 'test_progress'}
exec(compile(SOURCE, 'install_progress.py', 'exec'), SCOPE)


class ProgressTests(unittest.TestCase):
    def test_status(self):
        self.assertEqual(SCOPE['parse_status'](b'10|1/4 File check|Verifying 23 payload files...|run\n'),
                         (10, '1/4 File check', 'Verifying 23 payload files...', 'run'))
        self.assertEqual(SCOPE['parse_status'](b'100|Complete|Done|ok')[-1], 'ok')
        self.assertEqual(SCOPE['parse_status'](b'100|Failed|Check log|fail')[-1], 'fail')
        for bad in (b'', b'abc|A|B|run', b'101|A|B|run', b'10|A|B|ok', b'100|A|B|unknown',
                    b'5|A|B|run|extra', b'10||B|run', b'10|A|\xff|run', b'10|A|B\tC|run', b'a'*513):
            self.assertIsNone(SCOPE['parse_status'](bad))

    def test_stock_reboot_state_and_amber_accent(self):
        status = b'100|REBOOT TO STOCK FIRST|Reboot once, then tap Update again|stock'
        self.assertEqual(SCOPE['parse_status'](status),
                         (100, 'REBOOT TO STOCK FIRST', 'Reboot once, then tap Update again', 'stock'))
        for bad in (b'50|A|B|stock', b'100|A|B|amber', b'100|A|B|stock|extra',
                    b'100|REBOOT TO STOCK FIRST|' + b'x' * 101 + b'|stock'):
            self.assertIsNone(SCOPE['parse_status'](bad))
        self.assertIn("('stock',b'#FFA726')", SOURCE)
        self.assertIn("elif state == 'stock':", SOURCE)

    def test_countdown(self):
        self.assertEqual([SCOPE['remaining'](age) for age in (0, 30, 59.9, 60, 200)], [60, 30, 1, 0, 0])

    def test_optional_display_and_missing_status(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'banner.py'
            path.write_text(SOURCE)
            state = Path(d) / 'missing'
            self.assertIsNone(SCOPE['read_status'](str(state)))
            env = dict(os.environ, DISPLAY=':65530', XAUTHORITY='/nonexistent')
            proc = subprocess.run([sys.executable, '-m', 'py_compile', str(path)], timeout=5)
            self.assertEqual(proc.returncode, 0)
            proc = subprocess.run([sys.executable, str(path), str(state), str(os.getpid())],
                                  env=env, timeout=5)
            self.assertEqual(proc.returncode, 0)

    def test_pins_and_existing_hold(self):
        self.assertIn('MD5_APPUPGRADE_SH="' + hashlib.md5((ROOT/'installer/AppUpgrade').read_bytes()).hexdigest() + '"', INSTALL)
        for required in ('sleep 20', 'sleep "$HOLD_AFTER_SUCCESS_S"', 'sleep $((600 - WAITED))'):
            self.assertIn(required, ENTRY)
        self.assertIn('End: ', INSTALL)
        for pct in (10, 35, 70, 90):
            self.assertIn("progress_write '%d|" % pct, INSTALL)
        self.assertIn("progress_write '100|INSTALL COMPLETE", ENTRY)
        self.assertIn("progress_write '100|INSTALL FAILED", ENTRY)


if __name__ == '__main__':
    unittest.main()
