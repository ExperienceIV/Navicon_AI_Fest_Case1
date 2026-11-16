"""Create disposable data for the optional JS renderer smoke test."""
import json
import tempfile
from dispatcher.store import Store

with tempfile.TemporaryDirectory() as temp:
    store=Store(temp+'/ui.sqlite','demo')
    def create(text):
        return store.create_ticket({'author':'test-author','site':'Склад-1 (Клин)','text':text})['ticket_id']
    tid=create('Не проводится Z-42, неизвестная ошибка 99.')
    snap=store.snapshot()
    offer=next(t for t in snap['tickets'] if t['id']==tid)['offers'][0]
    store.offer_action(offer['id'],'accept',offer['agent_id'])
    create('Все отгрузки площадки стоят, семь человек видят неизвестную ошибку 81.')
    create('Подскажите, как создать заказ клиента, я впервые в системе.')
    create('<img src=x onerror=alert(1)> ничего не работает.')
    print(json.dumps(store.snapshot(),ensure_ascii=False))
