import json
import unittest
from unittest.mock import patch

from core.cloud_ocr import OCR_URL,OCR_MODELS,read_text,reread


class Response:
    status=200
    headers={'Content-Type':'application/json'}
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def read(self):
        return json.dumps({'choices':[{'message':{'content':'C'},'finish_reason':'stop'}],
                           'usage':{'total_tokens':12}}).encode()


class CloudOCRTests(unittest.TestCase):
    def test_real_request_shape_is_plain_text_and_cache_reuses_valid_reply(self):
        profile={'provider':'Qwen OCR（百炼）','model':OCR_MODELS[0],'url':OCR_URL,'key':'test-key',
                 '_plain_ocr':True,'stream':False,'max_output_tokens':512}
        image={'name':'Q1','image':'YQ=='}
        records=[]
        with patch('core.engine.urllib.request.build_opener') as mock:
            opener=mock.return_value;opener.open.return_value=Response()
            self.assertEqual(read_text(profile,image,records.append),'C')
            self.assertEqual(read_text(profile,image,records.append),'C')
        self.assertEqual(opener.open.call_count,1)
        req=opener.open.call_args.args[0]
        body=json.loads(req.data)
        self.assertEqual(body['model'],'qwen-vl-ocr')
        self.assertNotIn('response_format',body)
        self.assertNotIn('enable_thinking',body)
        self.assertEqual([p['type'] for p in body['messages'][0]['content']],['image_url','text'])
        self.assertEqual(len(body['messages']),1)
        self.assertEqual(profile['_meter'],{'calls':1,'tokens':12})
        self.assertTrue(records[-1]['cached'])

    def test_only_isolated_eligible_ink_reads_and_errors_fall_back(self):
        config={'_ocr':{'provider':'Qwen'},'max_calls':21}
        a,b={'id':'a'},{'id':'b'}
        photo={'name':'crop','tag':'已去掉印刷符号的图','image':'YQ=='}
        ink={qid:{'ink_state':'ink','ink_bbox':[.21,.31,.25,.34]} for qid in ('a','b')}
        with patch('core.cloud_ocr.read_text',return_value='B') as read:
            out=reread(config,[photo,photo],[a,b],ink,{'a':'glyph','b':'rewrite'},False,lambda _:None)
            self.assertEqual(out['a']['transcription'],'B')
            self.assertNotIn('b',out)
            self.assertIs(read.call_args.args[0]['_meter'],config['_meter'])
        with patch('core.cloud_ocr.read_text',side_effect=ValueError('connection')):
            self.assertEqual(reread(config,[photo],[a],ink,{'a':'glyph'},False,lambda _:None),{})
        with patch('core.cloud_ocr.read_text') as read:
            self.assertEqual(reread(config,[photo],[a],ink,{'a':'glyph'},False,lambda _:None),{})
            read.assert_not_called()
