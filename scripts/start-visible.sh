#!/usr/bin/env bash
set -u
radar_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
cd -- "$radar_root" || exit 1
printf 'Радар смены — запуск\nПапка: %s\n\n' "$radar_root"
if ! command -v python3 >/dev/null 2>&1; then
    printf 'Ошибка: Python 3 не найден. Нужен Python 3.11 или новее.\n'
    read -r -p 'Нажмите Enter, чтобы закрыть окно…' || true
    exit 1
fi
python3 --version
python3 "$radar_root/scripts/desktop.py" start --console
radar_status=$?
if [[ "$radar_status" -eq 0 ]]; then
    printf '\nПриложение открыто: http://127.0.0.1:8000\nСервер работает в фоне; журнал: %s/data/server.log\n' "$radar_root"
else
    printf '\nЗапуск не удался. Текст ошибки выше можно скопировать и прислать в чат.\n'
fi
if [[ -t 0 ]]; then
    read -r -p 'Нажмите Enter, чтобы закрыть окно…' || true
fi
exit "$radar_status"
