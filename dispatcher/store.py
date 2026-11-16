import contextlib
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .analysis import Analyzer, priority
from .xlsx import read_workbook
from .notifications import InternalCenter

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCE = ROOT.parent / 'Navicon-AI-Fest/Вложения/Данные_к_кейсу_01.xlsx'
TERMINAL = ('resolved', 'closed')


def dumps(value):
    return json.dumps(value, ensure_ascii=False)


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def iso_after(now, seconds):
    return (datetime.fromisoformat(now) + timedelta(seconds=seconds)).isoformat()


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


class DomainError(ValueError):
    pass


class Store:
    def __init__(self, path='data/radar.sqlite', mode=None):
        self.path = str(path)
        self.notification_adapter = InternalCenter()
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.analyzer = Analyzer(mode or os.getenv('APP_MODE', 'demo'))
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript((ROOT / 'migrations/001_initial.sql').read_text())
            db.execute('INSERT OR IGNORE INTO schema_migrations VALUES(1,?)', (utcnow(),))
            for k, v in {'clock_mode': 'wall', 'demo_now': utcnow(), 'offer_seconds': '60',
                         'long_wait_seconds': '300', 'waiting_weight': '1', 'default_complexity': '2', 'replay_dataset': ''}.items():
                db.execute('INSERT OR IGNORE INTO settings VALUES(?,?)', (k, v))
        if DEFAULT_SOURCE.exists():
            self.import_xlsx(DEFAULT_SOURCE.read_bytes(), DEFAULT_SOURCE.name)
        self.seed_agents()

    def connect(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None, factory=ClosingConnection)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA busy_timeout=30000')
        return db

    @contextlib.contextmanager
    def transaction(self):
        with contextlib.closing(self.connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def setting(self, db, key):
        return db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()[0]

    def now(self, db):
        return self.setting(db, 'demo_now') if self.setting(db, 'clock_mode') == 'replay' else utcnow()

    def set_setting(self, db, key, value):
        db.execute('UPDATE settings SET value=? WHERE key=?', (str(value), key))

    def ticket(self, db, tid):
        row = db.execute('SELECT * FROM tickets WHERE id=?', (tid,)).fetchone()
        if not row:
            raise DomainError('Обращение не найдено')
        return row

    def event(self, db, tid, kind, reason, actor='system', before=None, after=None, key=None):
        cur = db.execute('INSERT OR IGNORE INTO events(ticket_id,type,actor,before_state,after_state,reason,created_at,idempotency_key) VALUES(?,?,?,?,?,?,?,?)',
                         (tid, kind, actor, before, after, reason, self.now(db), key))
        return cur.lastrowid if cur.rowcount else None

    def notify(self, db, recipient, kind, content, key):
        db.execute('INSERT OR IGNORE INTO notifications(recipient,type,content,idempotency_key,created_at) VALUES(?,?,?,?,?)',
                   (recipient, kind, content, key, self.now(db)))

    def transition(self, db, tid, state, reason, actor='system'):
        t = self.ticket(db, tid)
        now = self.now(db)
        db.execute('UPDATE tickets SET state=?, updated_at=?,version=version+1,reason=?,resolved_at=? WHERE id=?',
                   (state, now, reason, now if state in TERMINAL else None, tid))
        self.event(db, tid, 'state_changed', reason, actor, t['state'], state)

    def import_xlsx(self, raw, name='Загруженный Excel'):
        data = read_workbook(raw)
        if data['errors']:
            # Atomic import: no silently truncated dataset and no partial company policy.
            return {'imported': False, 'errors': data['errors'], 'dataset_id': data['id']}
        ids = [r['source_id'] for r in data['messages']]
        if len(ids) != len(set(ids)):
            raise DomainError('Повторные исходные номера внутри файла')
        if len({g['id'] for g in data['groups']}) != 6 or {i['id'] for i in data['instructions']} != {'И-1', 'И-2', 'И-3', 'И-4', 'И-5', 'И-6'}:
            raise DomainError('Для набора нужны 6 групп и инструкции И-1…И-6')
        with self.transaction() as db:
            exists = db.execute('SELECT 1 FROM datasets WHERE id=?', (data['id'],)).fetchone()
            if exists:
                return {'imported': False, 'duplicate': True, 'dataset_id': data['id'], 'errors': []}
            # Differing policy is never silently substituted under existing analyses.
            for table, values, fields in [('support_groups', data['groups'], ('name', 'scope', 'restriction')),
                                          ('instructions', data['instructions'], ('title', 'text'))]:
                for v in values:
                    current = db.execute(f'SELECT * FROM {table} WHERE id=?', (v['id'],)).fetchone()
                    if current and any(current[k] != v[k] for k in fields):
                        raise DomainError('Изменён справочник ' + v['id'] + ': требуется отдельная миграция политики')
            for g in data['groups']:
                db.execute('INSERT OR IGNORE INTO support_groups VALUES(?,?,?,?)', (g['id'], g['name'], g['scope'], g['restriction']))
            for i in data['instructions']:
                db.execute('INSERT OR IGNORE INTO instructions VALUES(?,?,?,?)', (i['id'], i['title'], i['text'], data['id']))
            db.execute('INSERT INTO datasets VALUES(?,?,?)', (data['id'], name, self.now(db)))
            for m in data['messages']:
                db.execute('INSERT INTO source_messages(dataset_id,source_id,row_number,created_at,site,job,author,text) VALUES(?,?,?,?,?,?,?,?)',
                           (data['id'], *(m[k] for k in ('source_id', 'row_number', 'created_at', 'site', 'job', 'author', 'text'))))
            self.event(db, None, 'import', f'Импорт {name}: {len(ids)} исходных сообщений. Ещё не поступили в очередь.')
        return {'imported': True, 'dataset_id': data['id'], 'messages': len(ids), 'errors': []}

    def seed_agents(self):
        with self.transaction() as db:
            if db.execute('SELECT 1 FROM agents LIMIT 1').fetchone():
                return
            if db.execute('SELECT COUNT(*) FROM support_groups').fetchone()[0] < 6:
                return
            profiles = [('demo-1', 'Анна Белова', ['erp', 'users', 'first']),
                        ('demo-2', 'Михаил Орлов', ['erp', 'access', 'first']),
                        ('demo-3', 'Елена Волкова', ['accounting', 'users', 'first']),
                        ('demo-4', 'Денис Соколов', ['quality', 'access', 'first'])]
            for aid, name, groups in profiles:
                db.execute('INSERT OR IGNORE INTO employees VALUES(?,?,?,?)', (aid, name, 'Демонстрационный специалист', 'Демо'))
                db.execute('INSERT INTO agents(id,capacity,max_tasks) VALUES(?,6,3)', (aid,))
                db.executemany('INSERT INTO agent_groups VALUES(?,?)', [(aid, g) for g in groups])
                db.execute('INSERT INTO shifts(agent_id,starts_at,ends_at) VALUES(?,?,?)', (aid, '2020-01-01T00:00:00+00:00', '2035-01-01T00:00:00+00:00'))

    def instructions(self, db):
        return [dict(r) for r in db.execute('SELECT * FROM instructions ORDER BY id')]

    def agent_status(self, db, now=None):
        now = now or self.now(db)
        weight = float(self.setting(db, 'waiting_weight'))
        agents = []
        for row in db.execute('SELECT a.*,e.name FROM agents a JOIN employees e ON e.id=a.id ORDER BY a.id'):
            a = dict(row)
            a['groups'] = [r[0] for r in db.execute('SELECT group_id FROM agent_groups WHERE agent_id=? ORDER BY group_id', (a['id'],))]
            a['shifts'] = [dict(r) for r in db.execute('SELECT * FROM shifts WHERE agent_id=? ORDER BY starts_at', (a['id'],))]
            a['on_shift'] = any(s['starts_at'] <= now < s['ends_at'] for s in a['shifts'])
            active = list(db.execute('SELECT t.complexity,t.state FROM assignments a JOIN tickets t ON t.id=a.ticket_id WHERE a.agent_id=? AND a.finished_at IS NULL', (a['id'],)))
            pending = list(db.execute('SELECT t.complexity FROM offers o JOIN tickets t ON t.id=o.ticket_id WHERE o.agent_id=? AND o.state="pending"', (a['id'],)))
            a['load'] = sum(r['complexity'] * (weight if r['state'] == 'awaiting_clarification' else 1) for r in active) + sum(r['complexity'] for r in pending)
            a['active_tasks'], a['reserved_tasks'] = len(active), len(pending)
            a['normalized_load'] = a['load'] / a['capacity']
            agents.append(a)
        return agents

    def candidates(self, db, t, allow_overload=False):
        rejected = {r[0] for r in db.execute('SELECT agent_id FROM offers WHERE ticket_id=? AND cycle=? AND state IN("declined","expired","cancelled")', (t['id'], t['cycle']))}
        result = []
        for a in self.agent_status(db):
            reasons = []
            if not a['active']:
                reasons.append('Профиль отключён')
            if not a['on_shift']:
                reasons.append('Вне смены')
            if t['group_id'] not in a['groups']:
                reasons.append('Нет компетенции')
            if not a['available']:
                reasons.append('Не принимает новые')
            if not allow_overload and a['active_tasks'] + a['reserved_tasks'] >= a['max_tasks']:
                reasons.append('Достигнут лимит параллельных задач')
            if not allow_overload and a['load'] + t['complexity'] > a['capacity']:
                reasons.append('Недостаточно ёмкости')
            if not allow_overload and a['id'] in rejected:
                reasons.append('Уже отказался / срок истёк в этом цикле')
            a['exclusions'] = reasons
            a['eligible'] = not reasons
            result.append(a)
        return sorted(result, key=lambda a: (not a['eligible'], a['normalized_load'], a['last_assigned'] or '', a['id']))

    def make_offer(self, db, t, a, explanation):
        now = self.now(db)
        expiry = iso_after(now, int(self.setting(db, 'offer_seconds')))
        cur = db.execute('INSERT INTO offers(ticket_id,agent_id,state,cycle,created_at,expires_at,explanation) VALUES(?,?,"pending",?,?,?,?)',
                         (t['id'], a['id'], t['cycle'], now, expiry, explanation))
        self.transition(db, t['id'], 'offered', explanation)
        self.notify(db, a['id'], 'offer', f'Предложение №{cur.lastrowid} по обращению #{t["id"]}. {explanation}', f'offer:{cur.lastrowid}')

    def dispatch(self, db):
        now = self.now(db)
        for o in list(db.execute('SELECT * FROM offers WHERE state="pending" AND expires_at<=?', (now,))):
            db.execute('UPDATE offers SET state="expired",reason="Срок предложения истёк" WHERE id=?', (o['id'],))
            self.transition(db, o['ticket_id'], 'queued', 'Срок предложения истёк; резерв освобождён')
            self.notify(db, o['agent_id'], 'expired', f'Предложение #{o["id"]} истекло', f'expired:{o["id"]}')
        # Availability/shift/competence changes invalidate reservations, not accepted work.
        current = {a['id']: a for a in self.agent_status(db)}
        for o in list(db.execute('SELECT o.*,t.group_id FROM offers o JOIN tickets t ON t.id=o.ticket_id WHERE o.state="pending"')):
            a = current[o['agent_id']]
            if not a['active'] or not a['available'] or not a['on_shift'] or o['group_id'] not in a['groups']:
                db.execute('UPDATE offers SET state="cancelled",reason="Изменился допуск специалиста" WHERE id=?', (o['id'],))
                self.transition(db, o['ticket_id'], 'queued', 'Предложение отменено: специалист больше не доступен')
                self.notify(db, o['agent_id'], 'cancelled', f'Предложение #{o["id"]} отменено', f'cancelled:{o["id"]}')
        queue = list(db.execute('SELECT * FROM tickets WHERE state="queued" ORDER BY priority DESC,queued_at,id'))
        for t in queue:
            if (datetime.fromisoformat(now) - datetime.fromisoformat(t['queued_at'])).total_seconds() >= int(self.setting(db, 'long_wait_seconds')):
                self.notify(db, 'dispatcher', 'long_wait', f'Обращение #{t["id"]} долго ожидает. Приоритет И-5 не изменён.', f'long-wait:{t["id"]}:{t["cycle"]}')
            candidates = [a for a in self.candidates(db, t) if a['eligible']]
            if candidates:
                a = candidates[0]
                name = db.execute('SELECT name FROM support_groups WHERE id=?', (t['group_id'],)).fetchone()[0]
                others = '; '.join(f'{v["name"]}: {v["load"]:g}/{v["capacity"]}' for v in candidates[1:]) or 'других допустимых кандидатов нет'
                explanation = f'{name}; на смене; {a["load"]:g}/{a["capacity"]} усл. ед.; {others}. Выбор: нагрузка/ёмкость → давность назначения → ID.'
                self.make_offer(db, t, a, explanation)
            else:
                self.notify(db, 'dispatcher', 'no_candidate', f'Обращение #{t["id"]} в очереди: нет допустимого кандидата. Откройте причины исключения.', f'no-candidate:{t["id"]}:{t["cycle"]}')
        # Local outbox adapter: durable delivery into the internal notification center only.
        for notification in list(db.execute('SELECT * FROM notifications WHERE state="pending"')):
            try:
                self.notification_adapter.deliver(dict(notification))
                db.execute('UPDATE notifications SET state="delivered",delivered_at=?,error=NULL WHERE id=?', (now, notification['id']))
            except Exception as e:
                db.execute('UPDATE notifications SET state="failed",error=? WHERE id=?', (type(e).__name__, notification['id']))

    def tick(self):
        with self.transaction() as db:
            self.dispatch(db)

    def analysis_context(self, db, tid):
        """Retain known form facts across replies, with explicit disagreement tracking."""
        context, conflicts = {}, []
        for row in db.execute('SELECT metadata FROM messages WHERE ticket_id=? ORDER BY id', (tid,)):
            meta = json.loads(row[0])
            for field in ('affected_count', 'shipment_impact', 'document'):
                value = meta.get(field)
                if value is not None and value not in ('', 'unknown'):
                    if field in context and context[field] != value and field != 'document':
                        conflicts.append(f'{field}: поля сообщений содержат {context[field]} и {value}')
                    context[field] = value
        return context, conflicts

    def apply_context_conflicts(self, result, conflicts):
        if conflicts:
            result['needs_human_review'] = True
            result['review_reason'] = '; '.join(conflicts)
            result.setdefault('contradictions', []).extend(conflicts)
        return result

    def validate_imported_group(self, db, result):
        if not db.execute('SELECT 1 FROM support_groups WHERE id=?', (result.get('recommended_group_id'),)).fetchone():
            result.update({'recommended_group_id': None, 'needs_human_review': True,
                           'review_reason': 'Сначала импортируйте справочники групп и инструкции компании.',
                           'advice': '', 'next_action': 'Диспетчеру: импортировать исходный Excel и повторить анализ.'})
        return result

    def _new_message(self, db, payload, dataset=None, source_id=None, created_at=None):
        now = created_at or self.now(db)
        if dataset and source_id:
            existing = db.execute('SELECT ticket_id FROM messages WHERE dataset_id=? AND source_id=?', (dataset, source_id)).fetchone()
            if existing:
                return existing[0]
        author, site, text = payload['author'].strip(), payload['site'].strip(), payload['text']
        db.execute('INSERT OR IGNORE INTO employees VALUES(?,?,?,?)', (author, author, payload.get('job') or 'Не указана', site))
        # Explicit continuation requires same author, same document, and lexical evidence.
        # Similar reports are suggestions only. One author alone never merges cases.
        import re
        docs = re.findall(r'\b(?:Z|WM|R)-\d+\b', text, re.I)
        continuation = any(w in text.lower() for w in ('вспомнил', 'разобрался', 'так и не', 'по z-', 'не появился', 'после повторного входа'))
        linked = payload.get('_target_id')
        if not linked and continuation and docs:
            for previous in db.execute('SELECT m.*,t.author_id FROM messages m JOIN tickets t ON t.id=m.ticket_id WHERE t.author_id=? ORDER BY m.id DESC', (author,)):
                previous_docs = re.findall(r'\b(?:Z|WM|R)-\d+\b', previous['text'], re.I)
                if set(d.upper() for d in docs) & set(d.upper() for d in previous_docs):
                    linked = previous['ticket_id']
                    break
        # Access follow-up without common document: suggest a link instead of guessing identity.
        follow_up = None
        if linked and self.ticket(db, linked)['state'] in TERMINAL and not any(w in text.lower() for w in ('заказ провелся', 'заказ провёлся', 'проблема решена')):
            follow_up, linked = linked, None
        if linked:
            tid = linked
            self.event(db, tid, 'continuation', 'Явное продолжение: совпадают автор и документ; исходное сообщение сохранено', actor=author)
        else:
            cur = db.execute('INSERT INTO tickets(author_id,site,state,group_id,priority,complexity,summary,created_at,updated_at) VALUES(?,?,"new",NULL,1,2,?,?,?)',
                             (author, site, text[:160], now, self.now(db)))
            tid = cur.lastrowid
            self.event(db, tid, 'created', 'Обращение зарегистрировано', actor=author, after='new')
            self.notify(db, author, 'received', f'Обращение #{tid} принято', f'received:{tid}')
            if follow_up:
                db.execute('INSERT INTO ticket_links(ticket_a,ticket_b,type,evidence,confirmed) VALUES(?,?,"follow_up",?,1)',
                           (follow_up, tid, 'Новое сообщение автора после завершения; прежняя история сохранена.',))
        metadata = {k: payload.get(k) for k in ('site', 'job', 'author', 'document', 'affected_count', 'shipment_impact')}
        cur = db.execute('INSERT INTO messages(ticket_id,dataset_id,source_id,text,metadata,created_at) VALUES(?,?,?,?,?,?)', (tid, dataset, source_id, text, dumps(metadata), now))
        mid = cur.lastrowid
        previous_state = self.ticket(db, tid)['state']
        self.transition(db, tid, 'analyzing', 'Анализ сообщения')
        combined = '\n'.join(r[0] for r in db.execute('SELECT text FROM messages WHERE ticket_id=? ORDER BY id', (tid,)))
        try:
            context, conflicts = self.analysis_context(db, tid)
            result, model = self.analyzer.analyze(combined, context, self.instructions(db))
            self.apply_context_conflicts(result, conflicts)
            self.validate_imported_group(db, result)
        except Exception as e:
            result = {'summary': text[:160], 'needs_human_review': True, 'review_reason': 'Анализ недоступен. Сообщение сохранено; повторите анализ или исправьте вручную.', 'error_type': type(e).__name__}
            db.execute('INSERT INTO analyses(message_id,result,mode,model,prompt_version,created_at) VALUES(?,?,?,?,?,?)', (mid, dumps(result), self.analyzer.mode, 'error', '1', self.now(db)))
            self._cancel_pending(db, tid, 'Ошибка анализа; требуется проверка')
            has_assignment = db.execute('SELECT 1 FROM assignments WHERE ticket_id=? AND finished_at IS NULL', (tid,)).fetchone()
            self.transition(db, tid, previous_state if has_assignment else 'needs_review', result['review_reason'])
            self.notify(db, 'dispatcher', 'analysis_error', f'Ошибка анализа #{tid}. Данные сохранены.', f'analysis-error:{mid}')
            return tid
        result['analyzed_message_ids'] = [r[0] for r in db.execute('SELECT id FROM messages WHERE ticket_id=? ORDER BY id', (tid,))]
        db.execute('INSERT INTO analyses(message_id,result,mode,model,prompt_version,created_at) VALUES(?,?,?,?,?,?)', (mid, dumps(result), self.analyzer.mode, model, '1', self.now(db)))
        t = self.ticket(db, tid)
        assignment = db.execute('SELECT * FROM assignments WHERE ticket_id=? AND finished_at IS NULL', (tid,)).fetchone()
        changed = t['group_id'] and t['group_id'] != result['recommended_group_id']
        complexity = result['proposed_complexity'] or int(self.setting(db, 'default_complexity'))
        # Existing reservations/assignments retain reserved complexity until a reasoned edit.
        if assignment or db.execute('SELECT 1 FROM offers WHERE ticket_id=? AND state="pending"', (tid,)).fetchone():
            complexity = t['complexity']
        db.execute('UPDATE tickets SET group_id=?,priority=?,complexity=?,summary=?,version=version+1 WHERE id=?',
                   (result['recommended_group_id'], result['priority'], complexity, result['summary'], tid))
        if linked and any(w in text.lower() for w in ('заказ провелся', 'заказ провёлся', 'успешно провел', 'проблема решена')):
            self._resolve(db, tid, 'Решено по сообщению автора: ' + text, author)
        elif assignment:
            if result['needs_human_review']:
                self.notify(db, 'dispatcher', 'review', f'#{tid}: уточнение требует проверки: {result["review_reason"]}', f'assignment-review:{mid}')
            if changed:
                # Never silently move accepted work to an incompatible group.
                db.execute('UPDATE tickets SET group_id=? WHERE id=?', (t['group_id'], tid))
                self.notify(db, 'dispatcher', 'review', f'#{tid}: уточнение меняет компетенцию; требуется ручное переназначение.', f'group-change:{mid}')
            self.transition(db, tid, previous_state, 'Уточнение добавлено к текущей работе')
        elif result['needs_human_review']:
            self._cancel_pending(db, tid, 'Требуется ручная проверка анализа')
            self.transition(db, tid, 'needs_review', result['review_reason'])
            self.notify(db, 'dispatcher', 'review', f'#{tid}: {result["review_reason"]}', f'review:{mid}')
        elif previous_state == 'offered' and not changed:
            self.transition(db, tid, 'offered', 'Уточнение добавлено; предложение сохранено')
        elif result['advice']:
            self._cancel_pending(db, tid, 'Появилась безопасная рекомендация для автора')
            self.transition(db, tid, 'advice_sent', 'Автору предложен шаг по инструкции; решение не подтверждено')
            self.notify(db, author, 'advice', f'#{tid}: {result["advice"]}', f'advice:{mid}')
        else:
            self._cancel_pending(db, tid, 'Повторный анализ')
            db.execute('UPDATE tickets SET queued_at=COALESCE(queued_at,?) WHERE id=?', (self.now(db), tid))
            self.transition(db, tid, 'queued', 'Анализ завершён; требуется профильный специалист')
        self._suggest_links(db, tid, result)
        self.dispatch(db)
        return tid

    def _suggest_links(self, db, tid, analysis):
        t = self.ticket(db, tid)
        for other in db.execute('SELECT * FROM tickets WHERE id<>? AND site=? AND group_id=?', (tid, t['site'], t['group_id'])):
            reason = None
            if 'ошибка 81' in analysis.get('error_text', '') and 'ошибк' in other['summary'].lower() and '81' in other['summary']:
                reason = 'Совпадают площадка и ошибка 81; состояние общего инцидента не известно.'
            elif any(w in t['summary'].lower() for w in ('остатки', 'отчёт', 'отчет')) and any(w in other['summary'].lower() for w in ('остатки', 'отчёт', 'отчет')):
                reason = 'Похожие жалобы на отчёт одной площадки. Люди могут пересекаться; число не суммируется.'
            elif t['author_id'] == other['author_id'] and t['group_id'] == 'access':
                reason = 'Тот же автор и тема доступа; подтвердите связь вручную.'
            if reason:
                a, b = sorted((tid, other['id']))
                db.execute('INSERT OR IGNORE INTO ticket_links(ticket_a,ticket_b,type,evidence) VALUES(?,?,"possible_incident",?)', (a, b, reason))

    def _cancel_pending(self, db, tid, reason):
        for o in list(db.execute('SELECT * FROM offers WHERE ticket_id=? AND state="pending"', (tid,))):
            db.execute('UPDATE offers SET state="cancelled",reason=? WHERE id=?', (reason, o['id']))
            self.notify(db, o['agent_id'], 'cancelled', f'Предложение #{o["id"]} отменено: {reason}', f'cancelled:{o["id"]}')

    def _resolve(self, db, tid, comment, actor):
        t = self.ticket(db, tid)
        if t['state'] in TERMINAL:
            return
        now = self.now(db)
        self._cancel_pending(db, tid, comment)
        db.execute('UPDATE assignments SET finished_at=? WHERE ticket_id=? AND finished_at IS NULL', (now, tid))
        self.transition(db, tid, 'resolved', comment, actor)
        self.notify(db, t['author_id'], 'resolved', f'#{tid} завершено. Источник: {actor}. {comment}', f'resolved:{tid}:{t["cycle"]}')

    def create_ticket(self, payload, command_key=None):
        for k in ('author', 'site', 'text'):
            if not isinstance(payload.get(k), str) or not payload[k].strip():
                raise DomainError('Заполните поле ' + k)
        if len(payload['text']) > 12000 or len(payload['author']) > 80 or len(payload['site']) > 160:
            raise DomainError('Слишком длинное поле')
        if payload.get('affected_count') is not None and (type(payload['affected_count']) is not int or not 0 <= payload['affected_count'] <= 100000):
            raise DomainError('Число сотрудников должно быть целым неотрицательным либо неизвестным')
        if payload.get('shipment_impact', 'unknown') not in ('unknown', 'all_site', 'at_least_one', 'none'):
            raise DomainError('Неизвестное влияние на отгрузки')
        if payload.get('document'):
            # Metadata is separate; do not alter the immutable employee text.
            if len(payload['document']) > 80:
                raise DomainError('Слишком длинный номер документа')
        with self.transaction() as db:
            if command_key:
                row = db.execute('SELECT response FROM commands WHERE key=?', (command_key,)).fetchone()
                if row:
                    return json.loads(row[0])
            if payload.get('ticket_id'):
                target = self.ticket(db, int(payload['ticket_id']))
                if target['author_id'] != payload['author']:
                    raise DomainError('Уточнение может добавить автор выбранного обращения')
                # Force explicit continuation by retaining ticket ID, even without document.
                result = {'ticket_id': self._new_message(db, payload | {'_target_id': target['id']})}
            else:
                result = {'ticket_id': self._new_message(db, payload)}
            if command_key:
                db.execute('INSERT INTO commands VALUES(?,?)', (command_key, dumps(result)))
            return result

    def offer_action(self, oid, action, agent_id, reason=''):
        if not isinstance(reason, str) or len(reason) > 8000:
            raise DomainError('Некорректная причина')
        if action not in ('accept', 'decline'):
            raise DomainError('Неизвестное действие предложения')
        with self.transaction() as db:
            self.dispatch(db)
            o = db.execute('SELECT * FROM offers WHERE id=?', (oid,)).fetchone()
            if not o or o['agent_id'] != agent_id:
                raise DomainError('Предложение не найдено у этого специалиста')
            if o['state'] == 'accepted' and action == 'accept':
                return {'ok': True}
            if o['state'] != 'pending' or o['expires_at'] <= self.now(db):
                # Persist expirations, even when rejecting a late acceptance.
                return {'ok': False, 'error': 'Предложение истекло или уже обработано'}
            if action == 'decline':
                if not reason.strip():
                    raise DomainError('Укажите причину отказа')
                db.execute('UPDATE offers SET state="declined",reason=? WHERE id=?', (reason, oid))
                self.transition(db, o['ticket_id'], 'queued', 'Отказ специалиста: ' + reason, agent_id)
            else:
                # Under BEGIN IMMEDIATE reservation becomes assignment atomically.
                db.execute('UPDATE offers SET state="accepted" WHERE id=?', (oid,))
                now = self.now(db)
                db.execute('INSERT INTO assignments(ticket_id,agent_id,accepted_at) VALUES(?,?,?)', (o['ticket_id'], agent_id, now))
                db.execute('UPDATE agents SET last_assigned=? WHERE id=?', (now, agent_id))
                self.transition(db, o['ticket_id'], 'assigned', 'Специалист принял задачу', agent_id)
                t = self.ticket(db, o['ticket_id'])
                self.notify(db, t['author_id'], 'assigned', f'#{t["id"]}: специалист принял обращение', f'assigned:{oid}')
            self.dispatch(db)
        return {'ok': True}

    def ticket_action(self, tid, action, body):
        actor, reason = body.get('actor', 'dispatcher'), body.get('reason', '')
        if not isinstance(actor, str) or not isinstance(reason, str) or len(reason) > 8000:
            raise DomainError('Некорректный инициатор или комментарий')
        reason = reason.strip()
        with self.transaction() as db:
            self.dispatch(db)
            t = self.ticket(db, tid)
            assignment = db.execute('SELECT * FROM assignments WHERE ticket_id=? AND finished_at IS NULL', (tid,)).fetchone()
            assigned_actor = assignment and assignment['agent_id'] == actor
            is_author = actor == t['author_id']
            if action == 'reanalyze':
                if actor != 'dispatcher' or t['state'] != 'needs_review' or assignment:
                    raise DomainError('Повтор анализа доступен диспетчеру для карточек ручного разбора без исполнителя')
                latest = db.execute('SELECT * FROM messages WHERE ticket_id=? ORDER BY id DESC LIMIT 1', (tid,)).fetchone()
                combined = '\n'.join(m[0] for m in db.execute('SELECT text FROM messages WHERE ticket_id=? ORDER BY id', (tid,)))
                try:
                    context, conflicts = self.analysis_context(db, tid)
                    result, model = self.analyzer.analyze(combined, context, self.instructions(db))
                    self.apply_context_conflicts(result, conflicts)
                    self.validate_imported_group(db, result)
                except Exception as e:
                    self.event(db, tid, 'analysis_retry_failed', 'Повторный анализ недоступен: ' + type(e).__name__, actor)
                    return {'ok': False, 'error': 'Повторный анализ недоступен; исходные сообщения сохранены'}
                db.execute('INSERT INTO analyses(message_id,result,mode,model,prompt_version,created_at) VALUES(?,?,?,?,?,?)',
                           (latest['id'], dumps(result), self.analyzer.mode, model, '1', self.now(db)))
                db.execute('UPDATE tickets SET group_id=?,priority=?,complexity=?,summary=?,cycle=cycle+1,queued_at=COALESCE(queued_at,?) WHERE id=?',
                           (result['recommended_group_id'], result['priority'], result['proposed_complexity'] or int(self.setting(db, 'default_complexity')), result['summary'], self.now(db), tid))
                target = 'needs_review' if result['needs_human_review'] else 'advice_sent' if result['advice'] else 'queued'
                self.transition(db, tid, target, 'Повтор анализа: ' + (result['review_reason'] or result['next_action']), actor)
                if result['advice'] and target == 'advice_sent':
                    self.notify(db, t['author_id'], 'advice', result['advice'], f'advice-retry:{tid}:{t["version"]}')
            elif action == 'retry':
                if actor != 'dispatcher' or t['state'] != 'queued':
                    raise DomainError('Повторный подбор доступен диспетчеру только для очереди')
                db.execute('UPDATE tickets SET cycle=cycle+1 WHERE id=?', (tid,))
                self.event(db, tid, 'retry', reason or 'Диспетчер начал новый цикл подбора', actor)
            elif action == 'start':
                if t['state'] != 'assigned' or not assigned_actor:
                    raise DomainError('Начать может принявший задачу специалист')
                db.execute('UPDATE assignments SET started_at=? WHERE id=?', (self.now(db), assignment['id']))
                self.transition(db, tid, 'in_progress', 'Работа начата', actor)
            elif action in ('clarify', 'block'):
                if not reason:
                    raise DomainError('Укажите вопрос или причину')
                if not assigned_actor or t['state'] not in ('assigned', 'in_progress', 'blocked', 'awaiting_clarification'):
                    raise DomainError('Действие доступно текущему исполнителю активной задачи')
                state = 'awaiting_clarification' if action == 'clarify' else 'blocked'
                if state == 'blocked' and t['state'] == 'awaiting_clarification':
                    a = next(a for a in self.agent_status(db) if a['id'] == actor)
                    if a['load'] + t['complexity'] * (1 - float(self.setting(db, 'waiting_weight'))) > a['capacity']:
                        raise DomainError('Недостаточно ёмкости для полного веса блокировки; обратитесь к диспетчеру')
                self.transition(db, tid, state, reason, actor)
                self.notify(db, t['author_id'], 'clarification' if action == 'clarify' else 'blocked', f'#{tid}: {reason}', f'{action}:{tid}:{t["version"]}')
            elif action == 'resume':
                if not assigned_actor or t['state'] not in ('blocked', 'awaiting_clarification'):
                    raise DomainError('Возобновить может текущий исполнитель')
                a = next(a for a in self.agent_status(db) if a['id'] == actor)
                extra = t['complexity'] * (1 - float(self.setting(db, 'waiting_weight'))) if t['state'] == 'awaiting_clarification' else 0
                if a['load'] + extra > a['capacity']:
                    raise DomainError('Недостаточно ёмкости для возобновления: освободите ресурс или обратитесь к диспетчеру')
                self.transition(db, tid, 'in_progress', reason or 'Работа возобновлена', actor)
            elif action == 'resolve':
                if t['state'] == 'resolved':
                    return {'ok': True}
                if not reason:
                    raise DomainError('Нужен комментарий о решении')
                if not assigned_actor or t['state'] not in ('assigned', 'in_progress', 'blocked', 'awaiting_clarification'):
                    raise DomainError('Завершить может текущий исполнитель')
                self._resolve(db, tid, 'Завершено специалистом: ' + reason, actor)
            elif action == 'confirm_advice':
                if not is_author or t['state'] != 'advice_sent':
                    raise DomainError('Подтверждение доступно автору после рекомендации')
                self._resolve(db, tid, 'Автор подтвердил: рекомендация помогла', actor)
            elif action == 'not_helped':
                if not is_author or t['state'] != 'advice_sent':
                    raise DomainError('Действие доступно автору после рекомендации')
                db.execute('UPDATE tickets SET queued_at=?,cycle=cycle+1 WHERE id=?', (self.now(db), tid))
                self.transition(db, tid, 'queued', reason or 'Автор: рекомендация не помогла', actor)
            elif action == 'close':
                if actor != 'dispatcher' or not reason or t['state'] in TERMINAL:
                    raise DomainError('Для закрытия нужны диспетчер и причина; закрытое обращение менять нельзя')
                self._cancel_pending(db, tid, reason)
                db.execute('UPDATE assignments SET finished_at=? WHERE ticket_id=? AND finished_at IS NULL', (self.now(db), tid))
                self.transition(db, tid, 'closed', 'Закрыто без подтверждения решения: ' + reason, actor)
                self.notify(db, t['author_id'], 'closed', f'#{tid} закрыто: {reason}', f'closed:{tid}:{t["version"]}')
            elif action == 'edit':
                if actor != 'dispatcher' or not reason or t['state'] in TERMINAL:
                    raise DomainError('Исправление требует диспетчера, активного обращения и причины')
                group = body.get('group_id', t['group_id'])
                if not db.execute('SELECT 1 FROM support_groups WHERE id=?', (group,)).fetchone():
                    raise DomainError('Неизвестная группа')
                complexity = body.get('complexity', t['complexity'])
                if type(complexity) is not int or complexity not in (1, 2, 3):
                    raise DomainError('Сложность — 1, 2 или 3')
                count = body.get('affected_count')
                impact = body.get('shipment_impact', 'unknown')
                if count is not None and (type(count) is not int or count < 0 or count > 100000):
                    raise DomainError('Некорректное число сотрудников')
                if impact not in ('all_site', 'at_least_one', 'none', 'unknown'):
                    raise DomainError('Неизвестный масштаб отгрузок')
                p, rule = priority(count, impact)
                if assignment:
                    a = next(a for a in self.agent_status(db) if a['id'] == assignment['agent_id'])
                    if group not in a['groups']:
                        raise DomainError('Новая группа несовместима с исполнителем. Сначала переназначьте задачу.')
                    factor = float(self.setting(db, 'waiting_weight')) if t['state'] == 'awaiting_clarification' else 1
                    if a['load'] - t['complexity'] * factor + complexity * factor > a['capacity']:
                        raise DomainError('Изменение сложности превысит ёмкость; сначала освободите ресурс')
                self._cancel_pending(db, tid, 'Диспетчер исправил анализ')
                db.execute('UPDATE tickets SET group_id=?,complexity=?,priority=?,cycle=cycle+1,queued_at=COALESCE(queued_at,?) WHERE id=?', (group, complexity, p, self.now(db), tid))
                latest = db.execute('SELECT a.*,m.id AS mid FROM analyses a JOIN messages m ON m.id=a.message_id WHERE m.ticket_id=? ORDER BY a.id DESC LIMIT 1', (tid,)).fetchone()
                result = json.loads(latest['result']) if latest else {}
                result.update({'recommended_group_id': group, 'proposed_complexity': complexity, 'affected_count': count, 'shipment_impact': impact, 'priority': p, 'priority_reason': rule, 'needs_human_review': False, 'review_reason': '', 'manual_correction': reason})
                source_by_group = {'access': 'И-1', 'erp': 'И-2', 'users': 'И-4', 'accounting': 'И-2', 'quality': 'И-6'}
                result['advice'] = ''
                group_label = db.execute('SELECT name FROM support_groups WHERE id=?', (group,)).fetchone()[0]
                result['next_action'] = 'Диспетчер подтвердил маршрут: ' + group_label + '. Передать специалисту. Основание: ' + reason
                result['complexity_reason'] = 'Исправлено диспетчером: ' + reason
                result['evidence'] = [{'source_id': i['id'], 'supporting_quote': i['text']} for i in self.instructions(db)
                                      if i['id'] in {'И-5', source_by_group.get(group)}]
                result.setdefault('facts', []).append({'field': 'manual_correction', 'value': {'group': group, 'complexity': complexity, 'affected_count': count, 'shipment_impact': impact}, 'source': 'dispatcher', 'supporting_quote': reason})
                if latest:
                    db.execute('INSERT INTO analyses(message_id,result,mode,model,prompt_version,created_at) VALUES(?,?,?,?,?,?)', (latest['mid'], dumps(result), 'manual', 'dispatcher', '1', self.now(db)))
                self.event(db, tid, 'analysis_corrected', reason + '; ' + rule, actor)
                self.transition(db, tid, t['state'] if assignment else 'queued', 'Исправлено диспетчером: ' + reason, actor)
            elif action == 'reassign':
                if actor != 'dispatcher' or not reason or t['state'] in TERMINAL:
                    raise DomainError('Ручное назначение требует диспетчера, причины и активного обращения')
                aid = body.get('agent_id')
                allow = body.get('allow_overload') is True
                self._cancel_pending(db, tid, 'Ручное переназначение: ' + reason)
                db.execute('UPDATE assignments SET finished_at=? WHERE ticket_id=? AND finished_at IS NULL', (self.now(db), tid))
                db.execute('UPDATE tickets SET cycle=cycle+1 WHERE id=?', (tid,))
                t = self.ticket(db, tid)
                candidate = next((a for a in self.candidates(db, t, allow_overload=allow) if a['id'] == aid), None)
                if not candidate or candidate['exclusions']:
                    raise DomainError('Недопустимый кандидат: ' + '; '.join(candidate['exclusions'] if candidate else ['не найден']))
                if assignment:
                    self.notify(db, assignment['agent_id'], 'changed', f'#{tid}: диспетчер переназначил задачу. {reason}', f'assignment-changed:{assignment["id"]}:{t["cycle"]}')
                db.execute('UPDATE tickets SET queued_at=COALESCE(queued_at,?) WHERE id=?', (self.now(db), tid))
                self.make_offer(db, self.ticket(db, tid), candidate, ('Ручное предложение с разрешённой перегрузкой. ' if allow else 'Ручное предложение. ') + reason)
                self.event(db, tid, 'manual_assignment', reason, actor)
            else:
                raise DomainError('Недопустимое действие')
            self.dispatch(db)
        return {'ok': True}

    def update_agent(self, aid, body):
        with self.transaction() as db:
            a = db.execute('SELECT * FROM agents WHERE id=?', (aid,)).fetchone()
            if not a:
                raise DomainError('Специалист не найден')
            capacity, maximum = body.get('capacity', a['capacity']), body.get('max_tasks', a['max_tasks'])
            if type(capacity) is not int or type(maximum) is not int or not 1 <= capacity <= 100 or not 1 <= maximum <= 50:
                raise DomainError('Ёмкость 1–100; лимит задач 1–50')
            current = next(v for v in self.agent_status(db) if v['id'] == aid)
            if capacity < current['load'] or maximum < current['active_tasks'] + current['reserved_tasks']:
                raise DomainError('Нельзя уменьшить лимиты ниже занятого ресурса')
            groups = body.get('groups', current['groups'])
            valid = {r[0] for r in db.execute('SELECT id FROM support_groups')}
            if not isinstance(groups, list) or any(g not in valid for g in groups):
                raise DomainError('Неизвестная компетенция')
            assigned_groups = {r[0] for r in db.execute('SELECT t.group_id FROM assignments a JOIN tickets t ON t.id=a.ticket_id WHERE a.agent_id=? AND a.finished_at IS NULL', (aid,))}
            if not assigned_groups.issubset(set(groups)):
                raise DomainError('Сначала переназначьте принятые работы, затем удаляйте их компетенции')
            active, available = body.get('active', bool(a['active'])), body.get('available', bool(a['available']))
            if type(active) is not bool or type(available) is not bool:
                raise DomainError('Доступность и активность должны быть логическими значениями')
            db.execute('UPDATE agents SET active=?,available=?,capacity=?,max_tasks=? WHERE id=?', (int(active), int(available), capacity, maximum, aid))
            db.execute('DELETE FROM agent_groups WHERE agent_id=?', (aid,))
            db.executemany('INSERT INTO agent_groups VALUES(?,?)', [(aid, g) for g in set(groups)])
            if 'shift_start' in body or 'shift_end' in body:
                try:
                    start, end = datetime.fromisoformat(body['shift_start']), datetime.fromisoformat(body['shift_end'])
                    if not start.tzinfo or not end.tzinfo or end <= start:
                        raise ValueError()
                except (KeyError, ValueError, TypeError):
                    raise DomainError('Нужны начало и конец смены с часовым поясом, конец позже начала')
                db.execute('DELETE FROM shifts WHERE agent_id=?', (aid,))
                db.execute('INSERT INTO shifts(agent_id,starts_at,ends_at) VALUES(?,?,?)', (aid, start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat()))
            self.event(db, None, 'agent_updated', aid + ': ' + dumps(body), 'dispatcher')
            self.dispatch(db)
        return {'ok': True}

    def update_settings(self, body):
        with self.transaction() as db:
            for k, minimum, maximum in [('offer_seconds', 5, 3600), ('long_wait_seconds', 10, 86400), ('default_complexity', 1, 3)]:
                if k in body:
                    value = body[k]
                    if type(value) is not int or not minimum <= value <= maximum:
                        raise DomainError(f'{k}: допустимо {minimum}–{maximum}')
                    self.set_setting(db, k, value)
            if 'waiting_weight' in body:
                weight = body['waiting_weight']
                if type(weight) not in (int, float) or not 0 <= weight <= 1:
                    raise DomainError('Вес ожидания — от 0 до 1')
                # Increasing a discount may overload existing work. Refuse that change.
                old = self.setting(db, 'waiting_weight')
                self.set_setting(db, 'waiting_weight', weight)
                if any(a['load'] > a['capacity'] for a in self.agent_status(db)):
                    self.set_setting(db, 'waiting_weight', old)
                    raise DomainError('Новый вес превысит ёмкость действующих работ')
            self.event(db, None, 'settings_updated', dumps(body), 'dispatcher')
            self.dispatch(db)
        return {'ok': True}

    def retry_notifications(self):
        with self.transaction() as db:
            db.execute('UPDATE notifications SET state="pending",error=NULL WHERE state="failed"')
            self.event(db, None, 'notification_retry', 'Повтор доставки с прежними idempotency_key', 'dispatcher')
            self.dispatch(db)
        return {'ok': True}

    def confirm_link(self, lid, confirmed):
        with self.transaction() as db:
            link = db.execute('SELECT * FROM ticket_links WHERE id=?', (lid,)).fetchone()
            if not link:
                raise DomainError('Связь не найдена')
            db.execute('UPDATE ticket_links SET confirmed=? WHERE id=?', (1 if confirmed else -1, lid))
            self.event(db, link['ticket_a'], 'link_confirmed' if confirmed else 'link_rejected', link['evidence'] + ' Обращения, авторы и масштаб сохранены отдельно.', 'dispatcher', key=f'link:{lid}:{confirmed}')
        return {'ok': True}

    def replay(self, action, dataset=None, seconds=60):
        if self.analyzer.mode != 'demo':
            raise DomainError('Управление часами и replay доступны только в demo')
        with self.transaction() as db:
            if action == 'wall':
                if self.setting(db, 'clock_mode') == 'replay' and (db.execute('SELECT 1 FROM tickets LIMIT 1').fetchone()):
                    raise DomainError('Перед возвратом к реальному времени сбросьте демо, чтобы не смешивать хронологию')
                self.set_setting(db, 'clock_mode', 'wall')
            elif action == 'advance':
                if self.setting(db, 'clock_mode') != 'replay':
                    raise DomainError('Перемотка доступна в режиме replay')
                if type(seconds) is not int or not 1 <= seconds <= 86400:
                    raise DomainError('Шаг часов — 1…86400 секунд')
                selected = self.setting(db, 'replay_dataset')
                nxt = db.execute('SELECT MIN(s.created_at) FROM source_messages s WHERE s.dataset_id=? AND NOT EXISTS(SELECT 1 FROM messages m WHERE m.dataset_id=s.dataset_id AND m.source_id=s.source_id)', (selected,)).fetchone()[0]
                new_time = iso_after(self.now(db), seconds)
                # Never ingest future rows implicitly; prevent stepping beyond unseen arrivals.
                if nxt:
                    new_time = min(new_time, nxt) if nxt > self.now(db) else self.now(db)
                self.set_setting(db, 'demo_now', new_time)
            elif action in ('next', 'all'):
                dataset = dataset or self.setting(db, 'replay_dataset') or (db.execute('SELECT id FROM datasets ORDER BY created_at LIMIT 1').fetchone() or [''])[0]
                if not dataset or not db.execute('SELECT 1 FROM datasets WHERE id=?', (dataset,)).fetchone():
                    raise DomainError('Сначала импортируйте Excel')
                if self.setting(db, 'clock_mode') == 'wall' and db.execute('SELECT 1 FROM tickets LIMIT 1').fetchone():
                    raise DomainError('Для начала replay сбросьте демо. Новые пользовательские данные не удаляются автоматически.')
                existing_dataset = self.setting(db, 'replay_dataset')
                if existing_dataset and existing_dataset != dataset and db.execute('SELECT 1 FROM tickets LIMIT 1').fetchone():
                    raise DomainError('Перед сменой набора сбросьте демо')
                self.set_setting(db, 'clock_mode', 'replay')
                self.set_setting(db, 'replay_dataset', dataset)
                rows = list(db.execute('SELECT * FROM source_messages s WHERE dataset_id=? AND NOT EXISTS(SELECT 1 FROM messages m WHERE m.dataset_id=s.dataset_id AND m.source_id=s.source_id) ORDER BY created_at,row_number', (dataset,)))
                for row in rows[:1] if action == 'next' else rows:
                    current = self.setting(db, 'demo_now')
                    target_time = row['created_at']
                    # First message starts case time; subsequent moves never go backwards.
                    has_messages = db.execute('SELECT 1 FROM messages LIMIT 1').fetchone()
                    self.set_setting(db, 'demo_now', max(current, target_time) if has_messages else target_time)
                    self.dispatch(db)
                    payload = {k: row[k] for k in ('author', 'site', 'job', 'text')}
                    self._new_message(db, payload, dataset, row['source_id'], row['created_at'])
                self.event(db, None, 'replay_' + action, 'Поступление одного сообщения' if action == 'next' else 'Отдельный режим: анализ всего Excel, не пошаговая демонстрация')
            else:
                raise DomainError('Неизвестное действие replay')
            self.dispatch(db)
        return {'ok': True}

    def reset(self, confirmation):
        if self.analyzer.mode != 'demo' or confirmation != 'СБРОСИТЬ':
            raise DomainError('Сброс только в demo с подтверждением СБРОСИТЬ')
        with self.transaction() as db:
            for table in ('commands', 'notifications', 'events', 'ticket_links', 'assignments', 'offers', 'analyses', 'messages', 'tickets'):
                db.execute('DELETE FROM ' + table)
            db.execute('DELETE FROM shifts')
            db.execute('DELETE FROM agent_groups')
            db.execute('DELETE FROM agents')
            db.execute('DELETE FROM employees')
            self.set_setting(db, 'clock_mode', 'wall')
            self.set_setting(db, 'replay_dataset', '')
            self.set_setting(db, 'demo_now', utcnow())
            self.event(db, None, 'demo_reset', 'Демо сброшено пользователем с явным подтверждением. Исходные Excel сохранены.', 'dispatcher')
        self.seed_agents()
        return {'ok': True}

    def snapshot(self):
        with self.transaction() as db:
            self.dispatch(db)
            now = self.now(db)
            tickets = []
            for row in db.execute('SELECT t.*,e.name AS author_name FROM tickets t JOIN employees e ON e.id=t.author_id ORDER BY (t.state IN("resolved","closed")),t.priority DESC,t.created_at,t.id'):
                t = dict(row)
                latest = db.execute('SELECT a.* FROM analyses a JOIN messages m ON m.id=a.message_id WHERE m.ticket_id=? ORDER BY a.id DESC LIMIT 1', (t['id'],)).fetchone()
                t['analysis'] = json.loads(latest['result']) if latest else {}
                t['analysis_mode'] = latest['mode'] if latest else ''
                t['messages'] = [dict(r) | {'metadata': json.loads(r['metadata'])} for r in db.execute('SELECT * FROM messages WHERE ticket_id=? ORDER BY id', (t['id'],))]
                t['offers'] = [dict(r) for r in db.execute('SELECT o.*,e.name AS agent_name FROM offers o JOIN employees e ON e.id=o.agent_id WHERE ticket_id=? ORDER BY o.id DESC', (t['id'],))]
                t['assignments'] = [dict(r) for r in db.execute('SELECT a.*,e.name AS agent_name FROM assignments a JOIN employees e ON e.id=a.agent_id WHERE ticket_id=? ORDER BY a.id DESC', (t['id'],))]
                t['events'] = [dict(r) for r in db.execute('SELECT * FROM events WHERE ticket_id=? ORDER BY id DESC', (t['id'],))]
                t['candidates'] = self.candidates(db, row)
                t['wait_seconds'] = max(0, (datetime.fromisoformat(now) - datetime.fromisoformat(t['queued_at'])).total_seconds()) if t['queued_at'] and t['state'] == 'queued' else 0
                tickets.append(t)
            agents = self.agent_status(db)
            datasets = [dict(r) | {'total': db.execute('SELECT COUNT(*) FROM source_messages WHERE dataset_id=?', (r['id'],)).fetchone()[0], 'arrived': db.execute('SELECT COUNT(*) FROM messages WHERE dataset_id=?', (r['id'],)).fetchone()[0]} for r in db.execute('SELECT * FROM datasets ORDER BY created_at')]
            offers = list(db.execute('SELECT * FROM offers'))
            assignments = list(db.execute('SELECT * FROM assignments'))
            offer_delays = [(datetime.fromisoformat(o['created_at']) - datetime.fromisoformat(next(t['created_at'] for t in tickets if t['id'] == o['ticket_id']))).total_seconds() for o in offers]
            accept_delays = [(datetime.fromisoformat(a['accepted_at']) - datetime.fromisoformat(next(t['created_at'] for t in tickets if t['id'] == a['ticket_id']))).total_seconds() for a in assignments]
            no_candidate = len({n[0].split(':')[1] for n in db.execute('SELECT idempotency_key FROM notifications WHERE type="no_candidate"')})
            return {'mode': self.analyzer.mode, 'now': now, 'timezone': 'Europe/Moscow', 'settings': dict(db.execute('SELECT key,value FROM settings')),
                    'groups': [dict(r) for r in db.execute('SELECT * FROM support_groups')], 'instructions': self.instructions(db),
                    'agents': agents, 'tickets': tickets, 'datasets': datasets,
                    'links': [dict(r) for r in db.execute('SELECT * FROM ticket_links')],
                    'notifications': [dict(r) for r in db.execute('SELECT * FROM notifications ORDER BY id DESC LIMIT 300')],
                    'events': [dict(r) for r in db.execute('SELECT * FROM events ORDER BY id DESC LIMIT 300')],
                    'metrics': {'tickets': len(tickets), 'queued': sum(t['state'] == 'queued' for t in tickets),
                                'high': sum(t['priority'] == 3 and t['state'] not in TERMINAL for t in tickets),
                                'pending': sum(o['state'] == 'pending' for o in offers),
                                'available': sum(a['active'] and a['available'] and a['on_shift'] and a['load'] < a['capacity'] and a['active_tasks'] + a['reserved_tasks'] < a['max_tasks'] for a in agents),
                                'declined': sum(o['state'] == 'declined' for o in offers), 'expired': sum(o['state'] == 'expired' for o in offers),
                                'manual_edits': db.execute('SELECT COUNT(*) FROM events WHERE type="analysis_corrected"').fetchone()[0],
                                'without_candidate_share': no_candidate / len(tickets) if tickets else None,
                                'mean_seconds_to_offer': sum(offer_delays) / len(offer_delays) if offer_delays else None,
                                'mean_seconds_to_accept': sum(accept_delays) / len(accept_delays) if accept_delays else None}}
