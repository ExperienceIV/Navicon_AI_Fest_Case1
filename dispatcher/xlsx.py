"""Restricted XLSX reader: values only, no formula evaluation, no dependencies."""
import hashlib
import io
import posixpath
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
REL = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
GROUP_IDS = {'Доступы': 'access', 'Сопровождение 1С': 'erp', 'Ключевые пользователи': 'users',
             'Методологи учёта': 'accounting', 'Служба качества': 'quality', 'Первая линия': 'first'}


def read_workbook(raw):
    if len(raw) > 8_000_000:
        raise ValueError('Максимальный размер Excel — 8 МБ')
    errors, sheets = [], {}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if sum(f.file_size for f in z.infolist()) > 30_000_000:
                raise ValueError('Распакованный Excel слишком большой')
            def xml(path):
                data = z.read(path)
                if b'<!DOCTYPE' in data or b'<!ENTITY' in data:
                    raise ValueError('DTD и XML-сущности запрещены')
                return ET.fromstring(data)
            strings = [''.join(x.itertext()) for x in xml('xl/sharedStrings.xml').findall('m:si', NS)] if 'xl/sharedStrings.xml' in z.namelist() else []
            rels = {r.get('Id'): r.get('Target') for r in xml('xl/_rels/workbook.xml.rels')}
            for sheet in xml('xl/workbook.xml').findall('m:sheets/m:sheet', NS):
                target = rels[sheet.get(REL)]
                path = target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/' + target)
                rows = []
                for row in xml(path).findall('m:sheetData/m:row', NS):
                    number = int(row.get('r'))
                    if number < 4:
                        continue
                    cells, invalid = {}, False
                    for cell in row:
                        col = ''.join(c for c in cell.get('r', '') if c.isalpha())
                        if cell.find('m:f', NS) is not None:
                            errors.append(f'{sheet.get("name")}, строка {number}: формула не импортируется')
                            invalid = True
                        v = cell.find('m:v', NS)
                        value = v.text or '' if v is not None else ''
                        if cell.get('t') == 's':
                            value = strings[int(value)]
                        elif cell.get('t') == 'inlineStr':
                            inline = cell.find('m:is', NS)
                            value = ''.join(inline.itertext()) if inline is not None else ''
                        cells[col] = value
                    if not invalid and any(cells.values()):
                        rows.append((number, cells))
                sheets[sheet.get('name')] = rows
    except (zipfile.BadZipFile, KeyError, ET.ParseError, IndexError) as e:
        raise ValueError('Некорректный XLSX: ' + str(e)) from e
    for name in ('Обращения', 'Группы поддержки', 'Инструкции'):
        if name not in sheets:
            raise ValueError('Нет листа «' + name + '»')
    result = {'id': hashlib.sha256(raw).hexdigest(), 'messages': [], 'groups': [], 'instructions': [], 'errors': errors}
    for number, c in sheets['Обращения']:
        try:
            if not all(c.get(k, '').strip() for k in 'ABCDEF'):
                raise ValueError('не заполнены обязательные ячейки A–F')
            try:
                dt = datetime.strptime(c['B'], '%d.%m.%Y %H:%M')
            except ValueError:
                dt = datetime(1899, 12, 30) + timedelta(days=float(c['B']))
            result['messages'].append({'source_id': c['A'], 'created_at': dt.replace(tzinfo=ZoneInfo('Europe/Moscow')).astimezone(ZoneInfo('UTC')).isoformat(),
                                       'site': c['C'], 'job': c['D'], 'author': c['E'], 'text': c['F'], 'row_number': number})
        except (ValueError, OverflowError) as e:
            errors.append(f'Обращения, строка {number}: {e}')
    for number, c in sheets['Группы поддержки']:
        if c.get('A') not in GROUP_IDS or not c.get('B') or not c.get('C'):
            errors.append(f'Группы поддержки, строка {number}: неизвестная группа или пустые данные')
        else:
            result['groups'].append({'id': GROUP_IDS[c['A']], 'name': c['A'], 'scope': c['B'], 'restriction': c['C']})
    for number, c in sheets['Инструкции']:
        if not all(c.get(k) for k in 'ABC'):
            errors.append(f'Инструкции, строка {number}: пустые данные')
        else:
            result['instructions'].append({'id': c['A'], 'title': c['B'], 'text': c['C']})
    return result
