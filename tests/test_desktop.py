"""Desktop lifecycle without requiring a graphical session or opening sockets."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dispatcher.desktop import DesktopBackend


class DesktopTests(unittest.TestCase):
    def test_window_lifecycle_preserves_existing_database_and_stops_workers(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / 'radar.sqlite'
            with patch('dispatcher.desktop.ThreadingHTTPServer') as factory:
                server = factory.return_value
                server.server_port = 49152
                with DesktopBackend(db, 'demo') as backend:
                    self.assertEqual(backend.url, 'http://127.0.0.1:49152')
                    with backend.store.connect() as connection:
                        connection.execute("UPDATE settings SET value='123' WHERE key='offer_seconds'")
                self.assertTrue(backend.stop.is_set())
                self.assertFalse(backend.worker.is_alive())
                self.assertFalse(backend.timer.is_alive())
                server.shutdown.assert_called_once()
                server.server_close.assert_called_once()
                factory.assert_called_once()
                self.assertEqual(factory.call_args.args[0], ('127.0.0.1', 0))
                with DesktopBackend(db, 'demo') as reopened:
                    with reopened.store.connect() as connection:
                        value = connection.execute("SELECT value FROM settings WHERE key='offer_seconds'").fetchone()[0]
                    self.assertEqual(value, '123')


if __name__ == '__main__':
    unittest.main()
