"""Linux desktop shell. The existing UI runs in an embedded WebKit view."""
import argparse
import logging
import os
from pathlib import Path
import threading
from http.server import ThreadingHTTPServer

from .server import make_handler
from .store import Store

ROOT = Path(__file__).resolve().parents[1]


class DesktopBackend:
    def __init__(self, db, mode=None):
        self.store = Store(db, mode)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(self.store))
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.timer = threading.Thread(target=self.tick, daemon=True)

    def tick(self):
        while not self.stop.wait(1):
            try:
                self.store.tick()
            except Exception:
                logging.exception('Ошибка обработки таймеров')

    def __enter__(self):
        self.worker.start()
        self.timer.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.server.shutdown()
        self.server.server_close()
        self.worker.join()
        self.timer.join()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Navicon · Радар смены — настольное приложение Linux')
    parser.add_argument('--db', type=Path, default=Path(os.getenv('DATABASE_PATH', str(ROOT / 'data/radar.sqlite'))))
    parser.add_argument('--mode', choices=['demo', 'live'], default=os.getenv('APP_MODE', 'demo'))
    args = parser.parse_args(argv)
    try:
        import gi
        gi.require_version('Gtk', '3.0')
        gi.require_version('WebKit2', '4.1')
        from gi.repository import Gio, GLib, Gtk, WebKit2
    except (ImportError, ValueError) as error:
        parser.exit(1, f'Для desktop нужны PyGObject, GTK 3 и WebKit2 4.1: {error}\nСм. README.md.\n')

    if not Gtk.init_check()[0]:
        parser.exit(1, 'Нет доступа к графическому сеансу. Запустите ярлык из рабочего стола Linux.\n')

    class RadarApplication(Gtk.Application):
        def __init__(self):
            super().__init__(application_id='ru.navicon.RadarShift', flags=Gio.ApplicationFlags.FLAGS_NONE)
            self.window = None
            self.backend = None

        def do_activate(self):
            if self.window is not None:
                self.window.present()
                return
            try:
                self.backend = DesktopBackend(args.db.expanduser().resolve(), args.mode)
                self.backend.__enter__()
                self.window = Gtk.ApplicationWindow(application=self, title='Navicon · Радар смены')
                self.window.set_default_size(1440, 940)
                self.window.set_icon_name('applications-office')
                context = WebKit2.WebContext.new_ephemeral()
                view = WebKit2.WebView.new_with_context(context)
                view.get_settings().set_enable_developer_extras(False)
                view.connect('decide-policy', self.navigation)
                view.connect('web-process-terminated', self.crashed)
                self.window.add(view)
                view.load_uri(self.backend.url + '/')
                self.window.show_all()
            except Exception as error:
                logging.exception('Ошибка запуска desktop')
                dialog = Gtk.MessageDialog(message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.CLOSE,
                                           text='Не удалось запустить Navicon')
                dialog.format_secondary_text(str(error))
                dialog.run()
                dialog.destroy()
                self.quit()

        def navigation(self, view, decision, kind):
            if kind in (WebKit2.PolicyDecisionType.NAVIGATION_ACTION, WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION):
                uri = decision.get_navigation_action().get_request().get_uri()
                if kind == WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION or not uri.startswith(self.backend.url + '/'):
                    decision.ignore()
                    return True
            return False

        def crashed(self, view, reason):
            dialog = Gtk.MessageDialog(transient_for=self.window, modal=True, message_type=Gtk.MessageType.ERROR,
                                       buttons=Gtk.ButtonsType.OK, text='Окно приложения нужно перезагрузить')
            dialog.format_secondary_text('Данные сохранены. Нажмите OK для повторной загрузки интерфейса.')
            dialog.run()
            dialog.destroy()
            view.load_uri(self.backend.url + '/')

        def do_shutdown(self):
            if self.backend is not None and self.backend.worker.is_alive():
                self.backend.__exit__()
            Gtk.Application.do_shutdown(self)

    GLib.set_application_name('Navicon · Радар смены')
    return RadarApplication().run([])


if __name__ == '__main__':
    raise SystemExit(main())
