"""Single-process local HTTP application; no external runtime dependencies."""
import argparse
import json
import mimetypes
import os
import re
import threading
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .store import DomainError, Store

STATIC = Path(__file__).parent / 'static'


def make_handler(store):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'RadarLocal/1.0'

        def log_message(self, fmt, *args):
            # Never log employee text, keys or request bodies.
            if '/api/state' not in str(args):
                super().log_message(fmt, *args)

        def send(self, data, status=200, mime='application/json; charset=utf-8'):
            raw = json.dumps(data, ensure_ascii=False).encode() if mime.startswith('application/json') else data
            self.send_response(status)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.send_header('Referrer-Policy', 'no-referrer')
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            try:
                if path == '/api/state':
                    return self.send(store.snapshot())
                if path == '/api/health':
                    return self.send({'ok': True, 'mode': store.analyzer.mode, 'external_notifications': False})
                files = {'/': 'index.html', '/app.js': 'app.js', '/style.css': 'style.css'}
                if path in files:
                    file = STATIC / files[path]
                    return self.send(file.read_bytes(), mime=(mimetypes.guess_type(str(file))[0] or 'text/plain') + '; charset=utf-8')
                return self.send({'error': 'Не найдено'}, 404)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                self.send({'error': 'Ошибка чтения. Проверьте локальную базу и журнал сервера.'}, 500)

        def do_POST(self):
            try:
                host = self.headers.get('Host', '')
                origin = self.headers.get('Origin')
                expected = f'127.0.0.1:{self.server.server_port}'
                if host not in (expected, f'localhost:{self.server.server_port}'):
                    return self.send({'error': 'Сервер принимает только локальные запросы'}, 403)
                if origin and origin not in (f'http://{expected}', f'http://localhost:{self.server.server_port}'):
                    return self.send({'error': 'Запрос с другого сайта запрещён'}, 403)
                length = int(self.headers.get('Content-Length', 0))
                if not 0 < length <= 8_000_000:
                    raise DomainError('Тело запроса пустое или превышает 8 МБ')
                path = urllib.parse.urlparse(self.path).path
                raw = self.rfile.read(length)
                if path == '/api/import':
                    if not self.headers.get('Content-Type', '').startswith('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'):
                        raise DomainError('Ожидается XLSX')
                    result = store.import_xlsx(raw)
                    store.seed_agents()
                    return self.send(result, 200 if not result['errors'] else 422)
                if not self.headers.get('Content-Type', '').startswith('application/json'):
                    raise DomainError('Ожидается JSON')
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise DomainError('Ожидается объект JSON')
                if path == '/api/tickets':
                    return self.send(store.create_ticket(data, self.headers.get('Idempotency-Key')), 201)
                if m := re.fullmatch(r'/api/tickets/(\d+)/(\w+)', path):
                    return self.send(store.ticket_action(int(m[1]), m[2], data))
                if m := re.fullmatch(r'/api/offers/(\d+)/(accept|decline)', path):
                    result = store.offer_action(int(m[1]), m[2], data.get('agent_id'), data.get('reason', ''))
                    return self.send(result, 200 if result.get('ok') else 409)
                if m := re.fullmatch(r'/api/agents/([\w-]+)', path):
                    return self.send(store.update_agent(m[1], data))
                if m := re.fullmatch(r'/api/links/(\d+)', path):
                    return self.send(store.confirm_link(int(m[1]), data.get('confirmed') is True))
                if path == '/api/notifications/retry':
                    return self.send(store.retry_notifications())
                if path == '/api/settings':
                    return self.send(store.update_settings(data))
                if path == '/api/replay':
                    return self.send(store.replay(data.get('action'), data.get('dataset_id'), data.get('seconds', 60)))
                if path == '/api/reset':
                    return self.send(store.reset(data.get('confirmation')))
                return self.send({'error': 'Не найдено'}, 404)
            except (DomainError, ValueError, TypeError, KeyError) as e:
                return self.send({'error': str(e)}, 422)
            except Exception:
                traceback.print_exc()
                return self.send({'error': 'Операция не выполнена. Изменения отменены; проверьте журнал сервера.'}, 500)
    return Handler


def main():
    parser = argparse.ArgumentParser(description='Радар смены — локальный пилот')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--db', default=os.getenv('DATABASE_PATH', 'data/radar.sqlite'))
    parser.add_argument('--mode', choices=['demo', 'live'], default=os.getenv('APP_MODE', 'demo'))
    parser.add_argument('--import-xlsx', type=Path)
    args = parser.parse_args()
    store = Store(args.db, args.mode)
    if args.import_xlsx:
        print(json.dumps(store.import_xlsx(args.import_xlsx.read_bytes(), args.import_xlsx.name), ensure_ascii=False, indent=2))
        return
    server = ThreadingHTTPServer(('127.0.0.1', args.port), make_handler(store))
    stop = threading.Event()
    def timers():
        while not stop.wait(1):
            try:
                store.tick()
            except Exception as e:
                print('Ошибка обработки таймеров:', type(e).__name__, flush=True)
    threading.Thread(target=timers, daemon=True).start()
    print(f'Радар смены · {args.mode} · http://127.0.0.1:{args.port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()


if __name__ == '__main__':
    main()
