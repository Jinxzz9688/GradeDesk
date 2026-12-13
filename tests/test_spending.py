import unittest
from core.spending import guarded_call,SpendingStop
class SpendingTests(unittest.TestCase):
 def test_cache_and_provider_isolation(self):
  calls=[];writes=[]
  def net(*args):calls.append(1);return '{"ok":true}',{'usage':{'total_tokens':30},'model':'m','finish_reason':'stop'}
  c={'model':'m','url':'https://test','provider':'Qwen','_cache_write':lambda *a:writes.append(a)}
  guarded_call(c,'a',[],net);_,r=guarded_call(c,'a',[],net)
  self.assertEqual(len(calls),1);self.assertTrue(r['cached']);self.assertEqual(r['usage']['total_tokens'],0)
  c['model']='other';guarded_call(c,'a',[],net);self.assertEqual(len(calls),2)
 def test_request_stop_before_send(self):
  c={'max_calls':1}
  net=lambda *a:('{"a":1}',{'usage':{'total_tokens':10}})
  guarded_call(c,'one',[],net)
  with self.assertRaises(SpendingStop):guarded_call(c,'two',[],net)
 def test_token_stop_and_exact_reuse(self):
  c={'token_stop':15};net=lambda *a:('{"a":1}',{'usage':{'total_tokens':20}})
  guarded_call(c,'one',[],net)
  guarded_call(c,'one',[],net)
  with self.assertRaises(SpendingStop):guarded_call(c,'two',[],net)
 def test_bad_json_not_reused(self):
  c={};calls=[]
  def net(*a):calls.append(1);return 'bad',{'usage':{}}
  guarded_call(c,'one',[],net);guarded_call(c,'one',[],net);self.assertEqual(len(calls),2)
