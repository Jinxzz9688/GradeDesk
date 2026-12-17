import unittest
from unittest.mock import patch,MagicMock
import json
from core.grading_modes import connections,route_options,group_route
from core.dual_review import shared_reviewer
from core.engine import PROVIDERS,call_model
from core.tf_reader import tf_models

class Routing(unittest.TestCase):
    def test_adaptive(self):
        choice=dict(confirmed=True,type='选择题',answer='B')
        for mode in ('fast','precise'):
            g,r,s=connections(dict(timeout_seconds=80),'test','','',mode,official=True)
            audit=shared_reviewer(g,r)
            self.assertIs(audit['_meter'],g['_meter'])
            for strict,q,first,second in [
                (False,choice,'qwen3.8-flash','qwen3.7-plus'),
                (True,{},'qwen3.8-flash','qwen3.7-plus'),
                (False,{},'qwen3.7-plus','qwen3.8-max')]:
                self.assertEqual(group_route(g,strict,q),first)
                self.assertEqual(group_route(audit,strict,q),second)
                if mode=='precise':
                    self.assertEqual(group_route(shared_reviewer(g,g['_tie_breaker']),strict,q),'qwen3.8-max')
            self.assertEqual([m['model'] for m in tf_models(g) if m],['qwen3.8-max','qwen3.7-plus'])

    def test_fixed(self):
        label=next(k for k,v in route_options('precise').items() if v[0]=='qwen4-max')
        g,r,s=connections(dict(timeout_seconds=80),'test','','','precise',official=True,selection=label)
        self.assertEqual(group_route(g,False,{}),'qwen4-max')
        self.assertNotIn('_adaptive_stage',r)

    @patch('urllib.request.build_opener')
    def test_visual_providers(self,opener):
        response=opener.return_value.open.return_value.__enter__.return_value
        response.headers={}
        response.read.return_value=b'{"choices":[{"message":{"content":"{}"}}]}'
        for name in ('智谱 GLM 视觉','月之暗面 Kimi 视觉','百度千帆 文心视觉'):
            url,model=PROVIDERS[name]
            call_model(dict(provider=name,url=url,key='test',model=model),'read',[dict(name='test',image='YWJj')])
            request=opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url,url+'/chat/completions')
            body=json.loads(request.data)
            self.assertEqual(body['model'],model)
            self.assertEqual(body['messages'][1]['content'][-1]['type'],'image_url')
            self.assertNotIn('enable_thinking',body)
