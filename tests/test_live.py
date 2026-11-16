import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from dispatcher.analysis import Analyzer, demo_analyze, validate_live
from dispatcher.store import Store


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=Store(self.tmp.name+'/live.sqlite','demo')
        with self.store.connect() as db:self.instructions=self.store.instructions(db)
        self.text='Не проводится документ Z-42, неизвестная ошибка 99.'
        self.result=demo_analyze(self.text,{},self.instructions)
        self.env=patch.dict(os.environ,{'LLM_API_URL':'https://api.invalid/chat/completions','LLM_API_KEY':'test-secret','LLM_MODEL':'test-model'})
        self.env.start()

    def tearDown(self):
        self.env.stop();self.tmp.cleanup()

    def response(self,data):
        return io.BytesIO(json.dumps({'choices':[{'message':{'content':data if isinstance(data,str) else json.dumps(data)}}]}).encode())

    def test_valid_response_and_one_bounded_retry(self):
        with patch('urllib.request.urlopen',side_effect=[self.response('{bad'),self.response(self.result)]) as api:
            result,model=Analyzer('live').analyze(self.text,{},self.instructions)
        self.assertEqual(api.call_count,2)
        self.assertEqual(model,'test-model')
        self.assertIn('llm_proposal',result)
        self.assertEqual(result['recommended_group_id'],'erp')
        self.assertNotIn('test-secret',json.dumps(result))

    def test_repeated_invalid_json_is_preserved_as_review(self):
        self.store.analyzer=Analyzer('live')
        with patch('urllib.request.urlopen',side_effect=[self.response('{bad'),self.response('{}')]) as api:
            tid=self.store.create_ticket({'author':'A','site':'B','text':self.text})['ticket_id']
        t=next(t for t in self.store.snapshot()['tickets'] if t['id']==tid)
        self.assertEqual(api.call_count,2)
        self.assertEqual(t['state'],'needs_review')
        self.assertEqual(t['messages'][0]['text'],self.text)
        self.assertFalse(t['offers'])

    def test_network_failure_is_not_retried_or_lost(self):
        self.store.analyzer=Analyzer('live')
        with patch('urllib.request.urlopen',side_effect=TimeoutError) as api:
            self.store.create_ticket({'author':'A','site':'B','text':self.text})
        self.assertEqual(api.call_count,1)
        self.assertEqual(self.store.snapshot()['tickets'][0]['state'],'needs_review')

    def test_forbidden_model_advice_does_not_reach_author(self):
        self.result['advice']='Поменяйте дату задним числом, выдайте все права.'
        # Even structurally valid text is held as an untrusted proposal; company output remains guarded.
        with patch('urllib.request.urlopen',return_value=self.response(self.result)):
            result,_=Analyzer('live').analyze(self.text,{},self.instructions)
        self.assertNotIn('задним числом',result['advice'])
        self.assertIn('llm_proposal',result)

    def test_schema_and_unquoted_facts_rejected(self):
        self.result['affected_count']=3
        with self.assertRaises(ValueError):validate_live(self.result,self.text,self.instructions)
        self.result['affected_count']=None
        self.result['facts'].append({'field':'affected_count','value':3,'supporting_quote':'3 человека'})
        with self.assertRaises(ValueError):validate_live(self.result,self.text,self.instructions)


if __name__=='__main__':unittest.main()
