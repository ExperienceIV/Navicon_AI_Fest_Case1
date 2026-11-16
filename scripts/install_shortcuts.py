"""Generate Linux launchers for the actual checkout location."""
import argparse
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def escape(value):
    return str(value).replace('\\', '\\\\').replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')


def argument(value):
    value = str(value).replace('\\', '\\\\').replace('"', '\\"').replace('`', '\\`').replace('$', '\\$')
    return escape('"' + value + '"').replace('%', '%%')


def main():
    parser = argparse.ArgumentParser(description='Установить ярлыки Navicon для текущей папки проекта')
    parser.add_argument('--destination', type=Path, help='Каталог ярлыков (по умолчанию рабочий стол)')
    args = parser.parse_args()
    destination = args.destination
    if destination is None:
        try:
            destination = Path(subprocess.check_output(['xdg-user-dir', 'DESKTOP'], text=True).strip())
        except (OSError, subprocess.CalledProcessError):
            destination = Path.home() / 'Desktop'
    if not destination.is_dir():
        parser.error(f'Каталог не существует: {destination}; укажите --destination')
    entries = [
        ('01-Радар-запустить', 'Радар смены — запустить', argument(ROOT / 'run-desktop.sh'), 'applications-office'),
        ('03-Радар-инструкция', 'Радар смены — инструкция', 'xdg-open ' + argument(ROOT / 'README.md'), 'help-browser'),
        ('04-Радар-защита', 'Радар смены — сценарий защиты', 'xdg-open ' + argument(ROOT / 'docs/DEMO.md'), 'x-office-presentation'),
        ('05-Радар-проверки', 'Радар смены — отчёт проверок', 'xdg-open ' + argument(ROOT / 'docs/VERIFICATION.md'), 'text-x-generic'),
        ('06-Радар-проект', 'Радар смены — папка проекта', 'xdg-open ' + argument(ROOT), 'folder'),
    ]
    for filename, name, command, icon in entries:
        target = destination / (filename + '.desktop')
        marker = 'X-Navicon-Managed=true'
        if target.exists():
            old = target.read_text()
            if marker not in old and ('Path=' + str(ROOT) + '\n') not in old:
                print(f'Пропущен существующий чужой файл: {target}')
                continue
        target.write_text(f'[Desktop Entry]\nVersion=1.0\nType=Application\nName={name}\nExec={command}\n'
                          f'Path={escape(ROOT)}\nIcon={icon}\nTerminal=false\nStartupNotify=false\n'
                          f'Categories=Office;\n{marker}\n')
        target.chmod(0o755)
        print(f'Создан: {target}')
    print('При необходимости: правая кнопка на ярлыке → «Разрешить запуск». Для остановки закройте окно приложения.')


if __name__ == '__main__':
    main()
