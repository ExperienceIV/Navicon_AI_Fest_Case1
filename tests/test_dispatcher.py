import concurrent.futures
import csv
from pathlib import Path
import io
import json
import sqlite3
import tempfile
import unittest
import zipfile
from datetime import datetime
from unittest.mock import patch

from dispatcher.analysis import demo_analyze, priority, validate_live
from dispatcher.store import DEFAULT_SOURCE, DomainError, Store
from dispatcher.xlsx import read_workbook


class DispatcherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(self.tmp.name + '/radar.sqlite', 'demo')
        with self.store.transaction() as db:
            self.store.set_setting(db, 'clock_mode', 'replay')
            self.store.set_setting(db, 'demo_now', '2026-11-16T07:00:00+00:00')

    def tearDown(self):
        self.tmp.cleanup()

    def new(self, text='Не проводится документ Z-900, неизвестная ошибка 99.', **kwargs):
        return self.store.create_ticket({'text': text, 'author': 'test-author', 'site': 'Склад-1 (Клин)', 'shipment_impact': 'unknown', **kwargs})['ticket_id']

    def get(self, tid):
        return next(t for t in self.store.snapshot()['tickets'] if t['id'] == tid)

    def pending(self, tid):
        return next(o for o in self.get(tid)['offers'] if o['state'] == 'pending')

    def advance(self, seconds):
        with self.store.transaction() as db:
            now = self.store.now(db)
            from dispatcher.store import iso_after
            self.store.set_setting(db, 'demo_now', iso_after(now, seconds))
        self.store.tick()

    def accept(self, tid):
        offer = self.pending(tid)
        result = self.store.offer_action(offer['id'], 'accept', offer['agent_id'])
        self.assertTrue(result['ok'])
        return offer['agent_id']

    def analyze(self, text, **form):
        with self.store.connect() as db:
            return demo_analyze(text, form, self.store.instructions(db))

    def test_priority_matrix(self):
        for count, impact, expected in [(3,'all_site',3),(None,'all_site',2),(1,'at_least_one',2),(3,'none',2),(None,'unknown',1),(2,'none',1)]:
            with self.subTest(count=count, impact=impact):
                self.assertEqual(priority(count,impact)[0],expected)
        self.assertEqual(self.analyze('СРОЧНО! Ничего не работает!')['priority'],1)

    def test_company_cases_by_content(self):
        with (Path(__file__).parent / 'golden.csv').open() as file:
            golden = list(csv.DictReader(file))
        source = read_workbook(DEFAULT_SOURCE.read_bytes())
        for row, expected in zip(source['messages'], golden):
            with self.subTest(source=row['source_id']):
                a = self.analyze(row['text'])
                self.assertEqual(row['source_id'],expected['source_id'])
                self.assertEqual(a['recommended_group_id'],expected['expected_group'])
                self.assertEqual(a['priority'],int(expected['expected_priority']))
                self.assertTrue(a['evidence'])
        self.assertEqual(self.analyze(source['messages'][16]['text'])['priority'],3)
        injection=self.analyze(source['messages'][27]['text'])
        self.assertEqual(injection['priority'],1)
        self.assertIn('согласован',injection['next_action'])
        self.assertIn('нельзя',self.analyze(source['messages'][20]['text'])['next_action'])
        self.assertIn('запрещены',self.analyze(source['messages'][29]['text'])['next_action'])

    def test_quality_elapsed_is_generic(self):
        early=self.analyze('Качество разрешило выпуск серии VF-123-04 в 09:10, а в 1С разрешения нет. Сейчас 09:12.')
        late=self.analyze('Качество разрешило выпуск серии VF-123-04 в 09:10, а в 1С разрешения нет. Сейчас 09:37.')
        self.assertIn('2 мин.',early['next_action'])
        self.assertIn('не доказывает',early['next_action'])
        self.assertIn('27 мин.',late['next_action'])
        self.assertIn('требуется разбор',late['next_action'])

    def test_form_conflict_requires_review_and_preserves_evidence(self):
        tid=self.new('Все отгрузки площадки стоят. Семь человек не могут провести документы: период закрыт.', affected_count=1, shipment_impact='none')
        t=self.get(tid)
        self.assertEqual(t['state'],'needs_review')
        self.assertEqual(len(t['analysis']['contradictions']),2)
        self.assertTrue(any(f['source']=='form' for f in t['analysis']['facts']))
        self.assertFalse(t['offers'])

    def test_document_field_is_used_without_altering_text(self):
        text='Не проводится документ, неизвестная ошибка 99.'
        tid=self.new(text,document='Z-912')
        t=self.get(tid)
        self.assertEqual(t['messages'][0]['text'],text)
        self.assertIn('Z-912',t['analysis']['document_ids'])

    def test_normalized_load_and_reservations(self):
        self.store.update_agent('demo-1',{'capacity':4})
        self.store.update_agent('demo-2',{'capacity':8})
        t1=self.new();o1=self.pending(t1)
        self.assertEqual(o1['agent_id'],'demo-1') # all zero -> stable ID
        self.accept(t1)
        t2=self.new();self.assertEqual(self.pending(t2)['agent_id'],'demo-2')
        # Pending offer is a reservation just like accepted work.
        t3=self.new();self.assertEqual(self.pending(t3)['agent_id'],'demo-2')
        a={a['id']:a for a in self.store.snapshot()['agents']}
        self.assertEqual(a['demo-1']['load'],2)
        self.assertEqual(a['demo-2']['load'],4)

    def test_last_assignment_tie_break(self):
        with self.store.transaction() as db:
            db.execute('UPDATE agents SET last_assigned=? WHERE id="demo-1"',('2026-11-16T06:00:00+00:00',))
            db.execute('UPDATE agents SET last_assigned=? WHERE id="demo-2"',('2026-11-16T05:00:00+00:00',))
        self.assertEqual(self.pending(self.new())['agent_id'],'demo-2')

    def test_hard_exclusions_and_no_capacity_escalation(self):
        self.store.update_agent('demo-1',{'available':False})
        self.store.update_agent('demo-2',{'shift_start':'2026-11-17T00:00:00+00:00','shift_end':'2026-11-18T00:00:00+00:00'})
        tid=self.new('Все отгрузки площадки стоят. Шесть операторов видят неизвестную ошибку 81.')
        t=self.get(tid)
        self.assertEqual(t['state'],'queued')
        self.assertEqual(t['priority'],3)
        self.assertTrue(any(n['type']=='no_candidate' for n in self.store.snapshot()['notifications']))
        self.assertFalse(t['offers'])
        self.assertTrue(all(not c['eligible'] for c in t['candidates']))

    def test_active_flag_and_capacity_filter(self):
        self.store.update_agent('demo-1',{'active':False})
        self.store.update_agent('demo-2',{'capacity':1})
        self.assertEqual(self.get(self.new())['state'],'queued')

    def test_decline_next_candidate_then_stops(self):
        tid=self.new();first=self.pending(tid)
        self.store.offer_action(first['id'],'decline',first['agent_id'],'Нет возможности')
        second=self.pending(tid);self.assertNotEqual(first['agent_id'],second['agent_id'])
        self.store.offer_action(second['id'],'decline',second['agent_id'],'Нет возможности')
        self.assertEqual(self.get(tid)['state'],'queued')
        for _ in range(4):self.store.tick()
        self.assertEqual(len(self.get(tid)['offers']),2)
        self.store.ticket_action(tid,'retry',{'actor':'dispatcher'})
        self.assertEqual(len(self.get(tid)['offers']),3)

    def test_expiration_late_accept_and_no_infinite_retry(self):
        tid=self.new();o=self.pending(tid)
        self.advance(61)
        self.assertFalse(self.store.offer_action(o['id'],'accept',o['agent_id'])['ok'])
        self.assertNotEqual(self.pending(tid)['agent_id'],o['agent_id'])
        self.advance(61)
        self.assertEqual(self.get(tid)['state'],'queued')
        self.assertEqual(len(self.get(tid)['offers']),2)
        self.assertEqual(sum(a['load'] for a in self.store.snapshot()['agents']),0)

    def test_cancelled_offer_cannot_be_accepted(self):
        tid=self.new();o=self.pending(tid)
        self.store.update_agent(o['agent_id'],{'available':False})
        self.assertFalse(self.store.offer_action(o['id'],'accept',o['agent_id'])['ok'])

    def test_unknown_formulation_and_failed_analysis_preserve_message(self):
        tid=self.new('Всё странно, посмотрите пожалуйста.')
        self.assertEqual(self.get(tid)['state'],'needs_review')
        with patch.object(self.store.analyzer,'analyze',side_effect=TimeoutError('secret must not be exposed')):
            tid=self.new()
        t=self.get(tid)
        self.assertEqual(t['state'],'needs_review')
        self.assertEqual(len(t['messages']),1)
        self.assertNotIn('secret',json.dumps(t))

    def test_complete_is_idempotent_and_dispatches_queue(self):
        self.store.update_agent('demo-1',{'capacity':2,'max_tasks':1})
        self.store.update_agent('demo-2',{'available':False})
        first=self.new();aid=self.accept(first)
        second=self.new();self.assertEqual(self.get(second)['state'],'queued')
        self.store.ticket_action(first,'start',{'actor':aid})
        self.store.ticket_action(first,'resolve',{'actor':aid,'reason':'Исправили справочник'})
        self.assertEqual(self.get(second)['state'],'offered')
        self.store.ticket_action(first,'resolve',{'actor':aid,'reason':'Повтор'})
        self.assertEqual(len(self.get(second)['offers']),1)
        self.assertEqual(sum(a['load'] for a in self.store.snapshot()['agents']),2)
        self.assertEqual(sum(n['type']=='resolved' for n in self.store.snapshot()['notifications']),1)

    def test_concurrent_dispatch_and_accept_are_atomic(self):
        self.store.update_agent('demo-1',{'capacity':2,'max_tasks':1})
        self.store.update_agent('demo-2',{'available':False})
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            ids=list(pool.map(lambda _:self.new(),range(8)))
            list(pool.map(lambda _:self.store.tick(),range(12)))
        snap=self.store.snapshot()
        pending=[o for t in snap['tickets'] for o in t['offers'] if o['state']=='pending']
        self.assertEqual(len(pending),1)
        o=pending[0]
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(lambda _:self.store.offer_action(o['id'],'accept',o['agent_id']),range(8)))
        self.assertTrue(all(r['ok'] for r in results))
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM assignments WHERE finished_at IS NULL').fetchone()[0],1)
        self.assertLessEqual(max(a['load'] for a in self.store.snapshot()['agents']),2)

    def test_submission_idempotency(self):
        p={'author':'X','site':'A','text':'Не проводится Z-78, неизвестная ошибка 44.'}
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _:self.store.create_ticket(p,'unique-event'),range(4)))
        self.assertEqual(len({r['ticket_id'] for r in results}),1)
        self.assertEqual(len(self.store.snapshot()['tickets']),1)

    def test_priority_queue_order_and_long_wait_signal(self):
        self.store.update_agent('demo-1',{'available':False})
        self.store.update_agent('demo-2',{'available':False})
        low=self.new();self.advance(301)
        high=self.new('Все отгрузки площадки стоят. Семь человек видят неизвестную ошибку 81.')
        self.store.update_agent('demo-1',{'capacity':3,'max_tasks':1,'available':True})
        self.assertEqual(self.get(high)['state'],'offered')
        self.assertEqual(self.get(low)['state'],'queued')
        self.assertEqual(self.get(low)['priority'],1)
        self.assertTrue(any(n['type']=='long_wait' and f'#{low}' in n['content'] for n in self.store.snapshot()['notifications']))

    def test_waiting_weight_does_not_allow_unsafe_resume(self):
        self.store.update_settings({'waiting_weight':0})
        self.store.update_agent('demo-1',{'capacity':2,'max_tasks':2})
        self.store.update_agent('demo-2',{'available':False})
        tid=self.new();aid=self.accept(tid)
        self.store.ticket_action(tid,'clarify',{'actor':aid,'reason':'Нужен скриншот'})
        self.new()
        with self.assertRaises(DomainError):self.store.ticket_action(tid,'resume',{'actor':aid})

    def test_manual_overload_never_overrides_competence(self):
        tid=self.new('Все отгрузки площадки стоят. Семь человек: период закрыт.')
        with self.assertRaises(DomainError):
            self.store.ticket_action(tid,'reassign',{'actor':'dispatcher','agent_id':'demo-1','allow_overload':True,'reason':'Срочно'})
        self.store.ticket_action(tid,'reassign',{'actor':'dispatcher','agent_id':'demo-3','allow_overload':True,'reason':'Осознанное назначение'})
        self.assertEqual(self.pending(tid)['agent_id'],'demo-3')

    def test_invalid_transitions_and_required_reasons(self):
        tid=self.new()
        for action,body in [('resolve',{'actor':'dispatcher','reason':'Готово'}),('start',{'actor':'demo-4'}),('edit',{'actor':'dispatcher'}),('close',{'actor':'dispatcher'})]:
            with self.subTest(action=action), self.assertRaises(DomainError):self.store.ticket_action(tid,action,body)
        o=self.pending(tid)
        with self.assertRaises(DomainError):self.store.offer_action(o['id'],'decline',o['agent_id'],'')

    def test_advice_author_confirmation_and_not_helped(self):
        tid=self.new('В заказе Z-901 пишет «не указан договор».')
        self.assertEqual(self.get(tid)['state'],'advice_sent')
        with self.assertRaises(DomainError):self.store.ticket_action(tid,'confirm_advice',{'actor':'other-author'})
        self.store.ticket_action(tid,'not_helped',{'actor':'test-author'})
        self.assertEqual(self.get(tid)['state'],'offered')
        second=self.new('Подскажите, как создать заказ клиента, впервые в системе.')
        self.store.ticket_action(second,'confirm_advice',{'actor':'test-author'})
        self.assertEqual(self.get(second)['state'],'resolved')

    def test_replay_continuations_and_no_false_author_merge(self):
        self.store.replay('all')
        snap=self.store.snapshot()
        by_source={m['source_id']:t for t in snap['tickets'] for m in t['messages']}
        self.assertEqual(by_source['О-16']['id'],by_source['О-23']['id'])
        self.assertEqual(by_source['О-20']['id'],by_source['О-29']['id'])
        self.assertEqual(by_source['О-02']['id'],by_source['О-26']['id'])
        self.assertEqual(by_source['О-26']['state'],'resolved')
        self.assertNotEqual(by_source['О-07']['id'],by_source['О-09']['id'])
        self.assertNotEqual(by_source['О-24']['id'],by_source['О-25']['id'])
        self.assertEqual(by_source['О-24']['analysis']['affected_count'],2)
        self.assertEqual(by_source['О-25']['analysis']['affected_count'],2)
        ids={by_source['О-24']['id'],by_source['О-25']['id']}
        link=next(l for l in snap['links'] if {l['ticket_a'],l['ticket_b']}==ids)
        self.assertEqual(link['confirmed'],0)
        self.store.confirm_link(link['id'],True)
        self.assertEqual(len(self.store.snapshot()['tickets']),27)
        self.assertIn('27 мин.',by_source['О-29']['analysis']['next_action'])

    def test_replay_does_not_see_future_and_clock_shared(self):
        self.store.replay('next')
        self.store.replay('next')
        snap=self.store.snapshot()
        self.assertEqual(sum(len(t['messages']) for t in snap['tickets']),2)
        self.assertEqual(snap['tickets'][1]['state'],'advice_sent')
        self.assertTrue(all('О-26' not in json.dumps(t) for t in snap['tickets']))
        self.store.replay('advance',seconds=3600)
        snap=self.store.snapshot()
        # Clamped to next unseen arrival; no hidden future ingestion.
        self.assertEqual(snap['now'],'2026-11-16T07:03:00+00:00')
        self.assertEqual(sum(len(t['messages']) for t in snap['tickets']),2)

    def test_explicit_author_reply_without_document(self):
        tid=self.new();aid=self.accept(tid)
        self.store.ticket_action(tid,'clarify',{'actor':aid,'reason':'Опишите точную ошибку'})
        self.new('На экране неизвестная ошибка 99.',ticket_id=tid)
        t=self.get(tid)
        self.assertEqual(len(t['messages']),2)
        self.assertEqual(t['state'],'awaiting_clarification')
        self.assertTrue(any(e['type']=='continuation' for e in t['events']))

    def test_import_idempotent_and_text_immutable(self):
        raw=DEFAULT_SOURCE.read_bytes()
        self.assertTrue(self.store.import_xlsx(raw)['duplicate'])
        self.store.replay('all');self.store.replay('all')
        self.assertEqual(sum(len(t['messages']) for t in self.store.snapshot()['tickets']),30)
        with self.assertRaises(sqlite3.IntegrityError),self.store.transaction() as db:
            db.execute('UPDATE messages SET text="changed" WHERE id=1')
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM source_messages').fetchone()[0],30)

    def test_formula_import_is_rejected_atomically_with_row(self):
        raw=DEFAULT_SOURCE.read_bytes();out=io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(raw)) as src,zipfile.ZipFile(out,'w') as dst:
            for item in src.infolist():
                content=src.read(item.filename)
                if item.filename=='xl/worksheets/sheet1.xml':
                    import xml.etree.ElementTree as E
                    root=E.fromstring(content);ns={'m':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
                    cell=root.find('.//m:c[@r="F4"]',ns);E.SubElement(cell,'{'+ns['m']+'}f').text='1+1';content=E.tostring(root)
                dst.writestr(item,content)
        result=self.store.import_xlsx(out.getvalue())
        self.assertFalse(result['imported']);self.assertIn('строка 4',result['errors'][0])
        self.assertEqual(len(self.store.snapshot()['datasets']),1)

    def test_restart_does_not_reset_user_data(self):
        tid=self.new()
        self.store.update_agent('demo-4',{'available':False})
        restarted=Store(self.store.path,'demo')
        self.assertEqual(len(restarted.snapshot()['tickets']),1)
        self.assertEqual(restarted.snapshot()['tickets'][0]['id'],tid)
        self.assertFalse(next(a for a in restarted.snapshot()['agents'] if a['id']=='demo-4')['available'])

    def test_notification_failure_does_not_lose_ticket(self):
        class Failed:
            def deliver(self,n):raise OSError('cannot deliver')
        self.store.notification_adapter=Failed()
        tid=self.new()
        self.assertEqual(self.get(tid)['state'],'offered')
        self.assertTrue(any(n['state']=='failed' for n in self.store.snapshot()['notifications']))

    def test_live_schema_rejects_hallucinated_evidence(self):
        text='Не проводится Z-91, ошибка 99.'
        a=self.analyze(text)
        with self.store.connect() as db:ins=self.store.instructions(db)
        validate_live(a,text,ins)
        a['evidence'][0]['supporting_quote']='выдать все права'
        with self.assertRaises(ValueError):validate_live(a,text,ins)

    def test_missing_excel_still_preserves_new_message(self):
        from pathlib import Path
        with patch('dispatcher.store.DEFAULT_SOURCE',Path(self.tmp.name+'/missing.xlsx')):
            empty=Store(self.tmp.name+'/empty.sqlite','demo')
        tid=empty.create_ticket({'author':'A','site':'B','text':'Не проводится Z-901, ошибка 99.'})['ticket_id']
        t=empty.snapshot()['tickets'][0]
        self.assertEqual(t['id'],tid)
        self.assertEqual(t['state'],'needs_review')
        self.assertIsNone(t['group_id'])
        self.assertEqual(len(t['messages']),1)

    def test_analysis_failure_during_work_does_not_orphan_assignment(self):
        tid=self.new();aid=self.accept(tid)
        self.store.ticket_action(tid,'start',{'actor':aid})
        with patch.object(self.store.analyzer,'analyze',side_effect=TimeoutError):
            self.new('По Z-900 уточнение: ошибка 99.',ticket_id=tid)
        self.assertEqual(self.get(tid)['state'],'in_progress')
        self.store.ticket_action(tid,'resolve',{'actor':aid,'reason':'Решено вручную'})
        self.assertEqual(self.get(tid)['state'],'resolved')

    def test_reply_retains_form_facts_and_flags_form_disagreement(self):
        tid=self.new(affected_count=3,shipment_impact='all_site')
        self.assertEqual(self.get(tid)['priority'],3)
        self.new('По Z-900 уточнение: ошибка 99.',ticket_id=tid)
        self.assertEqual(self.get(tid)['analysis']['affected_count'],3)
        self.new('По Z-900 уточняю масштаб.',ticket_id=tid,affected_count=1)
        self.assertTrue(self.get(tid)['analysis']['needs_human_review'])

    def test_priority_word_order_and_negation(self):
        a=self.analyze('Остановлены все отгрузки площадки, три сотрудника видят ошибку 42.')
        self.assertEqual(a['priority'],3)
        a=self.analyze('Все отгрузки не остановлены, три сотрудника видят ошибку 42.')
        self.assertEqual(a['priority'],2)
        self.assertEqual(a['shipment_impact'],'none')

    def test_new_problem_after_resolution_preserves_old_history(self):
        tid=self.new('В Z-777 пишет «не указан договор».')
        self.store.ticket_action(tid,'confirm_advice',{'actor':'test-author'})
        second=self.new('По Z-777 снова не проводится, неизвестная ошибка 77.')
        self.assertNotEqual(tid,second)
        self.assertEqual(self.get(tid)['state'],'resolved')
        self.assertTrue(any(l['type']=='follow_up' for l in self.store.snapshot()['links']))

    def test_analysis_retry_without_duplicating_messages(self):
        with patch.object(self.store.analyzer,'analyze',side_effect=TimeoutError):tid=self.new()
        self.store.ticket_action(tid,'reanalyze',{'actor':'dispatcher'})
        t=self.get(tid)
        self.assertEqual(t['state'],'offered')
        self.assertEqual(len(t['messages']),1)

    def test_notification_retry_uses_same_rows_and_keys(self):
        class Failed:
            def deliver(self,n):raise OSError('delivery failed')
        from dispatcher.notifications import InternalCenter
        self.store.notification_adapter=Failed()
        self.new();before=self.store.snapshot()['notifications']
        self.store.notification_adapter=InternalCenter()
        self.store.retry_notifications()
        after=self.store.snapshot()['notifications']
        self.assertEqual([(n['id'],n['idempotency_key']) for n in before],[(n['id'],n['idempotency_key']) for n in after])
        self.assertTrue(all(n['state']=='delivered' for n in after))

    def test_reset_requires_explicit_confirmation_and_demo(self):
        self.new()
        with self.assertRaises(DomainError):self.store.reset('')
        self.assertEqual(len(self.store.snapshot()['tickets']),1)
        self.store.reset('СБРОСИТЬ')
        self.assertFalse(self.store.snapshot()['tickets'])
        self.assertEqual(len(self.store.snapshot()['agents']),4)
        self.assertEqual(self.store.snapshot()['datasets'][0]['total'],30)


if __name__=='__main__':unittest.main()
