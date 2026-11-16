"""Local desktop entry actions. Run by the user outside the Codex sandbox."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
PID = DATA / 'desktop-server.pid'
URL = 'http://127.0.0.1:8000'
CONSOLE = '--console' in sys.argv
LOCAL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def message(title, text, error=False):
    print(title + ': ' + text, file=sys.stderr if error else sys.stdout, flush=True)
    if CONSOLE or not (os.getenv('DISPLAY') or os.getenv('WAYLAND_DISPLAY')):
        return
    try:
        subprocess.run(['zenity', '--error' if error else '--info', '--title', title, '--text', text], check=False)
    except FileNotFoundError:
        print(title + ': ' + text, file=sys.stderr if error else sys.stdout)


def healthy():
    try:
        with LOCAL_HTTP.open(URL + '/api/health', timeout=1) as response:
            value = json.load(response)
            return value.get('ok') is True and value.get('external_notifications') is False
    except (OSError, ValueError, urllib.error.URLError):
        return False


def owned_process():
    try:
        pid = int(PID.read_text().strip())
        proc = Path('/proc') / str(pid)
        command = (proc / 'cmdline').read_bytes().split(b'\0')
        if pid <= 1 or b'dispatcher.server' not in command or (proc / 'cwd').resolve() != ROOT:
            return None
        return pid
    except (OSError, ValueError):
        return None


def start():
    if not healthy():
        DATA.mkdir(exist_ok=True)
        running = owned_process()
        if not running:
            with (DATA / 'server.log').open('ab') as log:
                process = subprocess.Popen([sys.executable, '-m', 'dispatcher.server', '--port', '8000'], cwd=ROOT,
                                           stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
            PID.write_text(str(process.pid))
        for _ in range(50):
            if healthy():
                break
            if not running and process.poll() is not None:
                PID.unlink(missing_ok=True)
                details = (DATA / 'server.log').read_text(errors='replace')[-6000:]
                message('Радар смены — ошибка запуска', 'Сервер завершился при запуске.\n\n' + details, True)
                return 1
            time.sleep(0.2)
        else:
            details = (DATA / 'server.log').read_text(errors='replace')[-3000:] if (DATA / 'server.log').exists() else ''
            message('Радар смены — ошибка запуска', 'Сервер не ответил на порту 8000.\nЖурнал: ' + str(DATA / 'server.log') + '\n' + details, True)
            return 1
    subprocess.Popen(['xdg-open', URL], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return 0


def stop():
    pid = owned_process()
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        PID.unlink(missing_ok=True)
        message('Радар смены', 'Сервер, запущенный ярлыком, остановлен. Обращения сохранены в базе.')
    else:
        message('Радар смены', 'Сервер от ярлыка не запущен. Если запускали приложение в терминале, остановите его там клавишами Ctrl+C.')
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['start', 'stop'])
    parser.add_argument('--console', action='store_true', help='Выводить ошибки в терминал без диалоговых окон')
    args = parser.parse_args()
    raise SystemExit(start() if args.action == 'start' else stop())
