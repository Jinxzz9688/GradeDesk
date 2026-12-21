import io
import json
import unittest
from unittest.mock import patch
from core import engine
from core.answers import generate_answers
from core.model_response import consume_stream, request_options
from core.spending import guarded_call


def stream(*chunks, done=True):
    text = ''.join('data: ' + json.dumps(c, ensure_ascii=False) + '\r\n\r\n' for c in chunks)
    if done:
        text += 'data: [DONE]\r\n\r\n'
    return io.BytesIO(text.encode())


def part(text=None, finish=None, **delta):
    return {'id': 'response-test', 'choices': [{'index': 0, 'delta': {'content': text, **delta}, 'finish_reason': finish}]}


class ResponseTests(unittest.TestCase):
    def test_automatic_capacity_without_8192_fallback(self):
        self.assertEqual(request_options({'model':'qwen3.8-27b'})['max_tokens'],131072)
        self.assertNotIn('max_tokens',request_options({'model':'custom-model'}))
        self.assertEqual(request_options({'model':'qwen3.8-27b','max_output_tokens':'16384'})['max_tokens'],16384)

    def test_top_level_array_is_normalized_for_item_tasks(self):
        raw = '[{"id":"Q1","transcription":"abc","is_blank":false,"uncertain":false}]'
        self.assertEqual(engine.parse_json(raw)['items'][0]['id'], 'Q1')

    def test_top_level_array_is_normalized_for_question_tasks(self):
        raw = '[{"id":"Q1","page":1,"prompt":"x","rubric":"y"}]'
        self.assertEqual(engine.parse_json(raw)['questions'][0]['id'], 'Q1')

    def test_sse_with_reasoning_unicode_and_usage_only_tail(self):
        rec = {'output': ''}
        consume_stream(stream(part(reasoning_content='不能拼入答案'), part('{"答案":'),
                              part('"书"}'), part(finish='stop'),
                              {'choices': [], 'usage': {'total_tokens': 23}}), rec)
        self.assertEqual(engine.parse_json(rec['output'], rec), {'答案': '书'})
        self.assertEqual(rec['usage']['total_tokens'], 23)
        self.assertEqual(rec['response_id'], 'response-test')

    def test_stream_eof_keeps_partial_but_rejects(self):
        rec = {'output': ''}
        with self.assertRaisesRegex(ValueError, '提前结束'):
            consume_stream(stream(part('{"questions":['), done=False), rec)
        self.assertEqual(rec['output'], '{"questions":[')
        self.assertFalse(rec['stream_complete'])

    def test_length_is_rejected_even_with_valid_json_and_not_cached(self):
        config = {}
        net = lambda *a: ('{"questions":[]}', {'finish_reason': 'length', 'usage': {'total_tokens': 8192}})
        raw, rec = guarded_call(config, 'test', [], net)
        with self.assertRaisesRegex(ValueError, '输出被截断'):
            engine.parse_json(raw, rec)
        self.assertEqual(config['_cache'], {})
        self.assertEqual(config['_meter']['tokens'], 8192)

    def test_error_record_not_cached_or_accepted(self):
        config = {}
        raw, rec = guarded_call(config, 'test', [], lambda *a: ('{}', {'error': '接收失败', 'usage': {}}))
        self.assertEqual(config['_cache'], {})
        with self.assertRaisesRegex(ValueError, '接收失败'):
            engine.parse_json(raw, rec)

    def test_output_limit_changes_request_cache(self):
        config = {};calls = []
        def net(*args):
            calls.append(1)
            return '{}', {'finish_reason': 'stop', 'usage': {}}
        guarded_call(config, 'test', [], net)
        guarded_call(config, 'test', [], net)
        config['max_output_tokens'] = 16384
        guarded_call(config, 'test', [], net)
        self.assertEqual(len(calls), 2)

    def test_transport_sends_stream_and_preserves_http_metadata(self):
        response = stream(part('{"ok":true}'), part(finish='stop'), {'usage': {'total_tokens': 8}})
        response.status = 200
        response.headers = {'Content-Type': 'text/event-stream', 'x-request-id': 'request-test'}
        config = {'url': 'https://unit.invalid/v1', 'key': 'test-secret', 'model': 'qwen-test', 'provider': 'Qwen'}
        with patch('core.engine.urllib.request.build_opener') as opener:
            opener.return_value.open.return_value = response
            raw, rec = engine._call_model_network(config, 'test', [])
            body = json.loads(opener.return_value.open.call_args.args[0].data)
        self.assertTrue(body['stream'])
        self.assertEqual(body['stream_options'], {'include_usage': True})
        self.assertEqual(body['response_format'], {'type': 'json_object'})
        self.assertFalse(body['enable_thinking'])
        self.assertEqual(rec['request_id'], 'request-test')
        self.assertEqual(engine.parse_json(raw, rec), {'ok': True})
        self.assertNotIn('test-secret', json.dumps(rec))

    def test_qwen_low_thinking_caps_thinking_budget_and_hub_enables_streaming(self):
        response = stream(part('{"ok":true}'), part(finish='stop'), {'usage': {'total_tokens': 8}})
        response.status = 200
        response.headers = {'Content-Type': 'text/event-stream'}
        config = {
            'url': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
            'key': 'test-secret',
            'model': 'qwen3.8-max',
            'provider': '阿里百炼（通义千问 Qwen）',
            'thinking_mode': 'low',
        }
        with patch('core.engine.urllib.request.build_opener') as opener:
            opener.return_value.open.return_value = response
            engine._call_model_network(config, 'test', [])
            body = json.loads(opener.return_value.open.call_args.args[0].data)
        self.assertTrue(body['stream'])
        self.assertTrue(body['enable_thinking'])
        self.assertEqual(body['thinking_budget'], 1024)

        from core.model_registry import default_hub_config, resolve_hub_stages
        hub = default_hub_config()
        hub['enabled'] = True
        stages = resolve_hub_stages(hub, {'timeout_seconds': 90})
        self.assertTrue(stages['analyze']['stream'])
        self.assertGreaterEqual(stages['analyze']['timeout_seconds'], 180)

    def test_doubao_disables_thinking(self):
        response = io.BytesIO(json.dumps({'choices': [{'message': {'content': '{"ok":true}'}, 'finish_reason': 'stop'}]}).encode())
        response.status = 200;response.headers = {'Content-Type': 'application/json'}
        config = {'url': 'https://unit.invalid/v1', 'key': 'test', 'model': 'doubao-seed-2-0-mini-260428', 'provider': 'Doubao Seed 2.0 mini', 'stream': False}
        with patch('core.engine.urllib.request.build_opener') as opener:
            opener.return_value.open.return_value = response
            raw, rec = engine._call_model_network(config, 'test', [])
            body = json.loads(opener.return_value.open.call_args.args[0].data)
        self.assertEqual(body['thinking'], {'type': 'disabled'})
        self.assertEqual(engine.parse_json(raw, rec), {'ok': True})

    def test_openai_luna_request_uses_compatible_options(self):
        response = io.BytesIO(json.dumps({'choices':[{'message':{'content':'{"ok":true}'},'finish_reason':'stop'}]}).encode())
        response.status = 200;response.headers = {'Content-Type':'application/json'}
        config = {'url':'https://api.openai.com/v1','key':'test','model':'gpt-6-luna',
                  'provider':'OpenAI GPT（可编辑模型ID）','max_output_tokens':'4096'}
        with patch('core.engine.urllib.request.build_opener') as opener:
            opener.return_value.open.return_value = response
            raw,rec = engine._call_model_network(config,'test',[{'name':'test','image':'AA=='}])
            req = opener.return_value.open.call_args.args[0]
            body = json.loads(req.data)
        self.assertEqual(req.full_url,'https://api.openai.com/v1/chat/completions')
        self.assertEqual(body['max_completion_tokens'],4096)
        self.assertNotIn('max_tokens',body)
        self.assertEqual(body['reasoning_effort'],'none')
        self.assertEqual(body['response_format'],{'type':'json_object'})
        self.assertEqual(engine.parse_json(raw,rec),{'ok':True})

    def test_nonstream_json_remains_supported(self):
        response = io.BytesIO(json.dumps({'choices': [{'message': {'content': '{}'}, 'finish_reason': 'stop'}]}).encode())
        response.status = 200;response.headers = {'Content-Type': 'application/json'}
        with patch('core.engine.urllib.request.build_opener') as opener:
            opener.return_value.open.return_value = response
            raw, rec = engine._call_model_network({'url': 'https://unit.invalid', 'key': 'test', 'model': 'm'}, 'test', [])
        self.assertEqual(engine.parse_json(raw, rec), {})

    def test_network_error_keeps_diagnostics_no_retry(self):
        with patch('core.engine.urllib.request.build_opener') as opener:
            opener.return_value.open.side_effect = TimeoutError('test')
            raw, rec = engine._call_model_network({'url': 'https://unit.invalid', 'key': 'secret', 'model': 'm'}, 'test', [])
            self.assertEqual(opener.return_value.open.call_count, 1)
        with self.assertRaisesRegex(ValueError, '等待超时'):
            engine.parse_json(raw, rec)
        self.assertFalse(rec['usage_known'])


def question(page):
    return {'id': 'Q1', 'page': page, 'label': '1', 'type': '填空', 'prompt': 'fast',
            'answer': 'faster', 'rubric': '拼写正确', 'needs_context': False, 'bbox': None}


class AnswerPageTests(unittest.TestCase):
    def test_pages_separate_with_all_context_and_unique_ids(self):
        pages = [{'name': 'p1'}, {'name': 'p2'}, {'name': 'context'}];calls = []
        def fake(config, prompt, images):
            calls.append(prompt)
            self.assertEqual(images, pages)
            return json.dumps({'questions': [question(len(calls))]}), {}
        with patch('core.engine.call_model', fake):
            obj = generate_answers({}, 'test', pages, 2, lambda r: None)
        self.assertEqual([q['page'] for q in obj['questions']], [1, 2])
        self.assertEqual(len({q['id'] for q in obj['questions']}), 2)

    def test_wrong_page_does_not_silently_remap(self):
        with patch('core.engine.call_model', return_value=(json.dumps({'questions': [question(2)]}), {})):
            with self.assertRaisesRegex(ValueError, '其他页'):
                generate_answers({}, 'test', [], 2, lambda r: None)

    def test_reference_only_page_allowed(self):
        answers = [(json.dumps({'questions': [], 'notes': '阅读材料'}), {}), (json.dumps({'questions': [question(2)]}), {})]
        with patch('core.engine.call_model', side_effect=answers):
            obj = generate_answers({}, 'test', [], 2, lambda r: None)
        self.assertEqual(len(obj['questions']), 1)



    def test_doubao_trailing_garbage_and_double_bracket_recovery(self):
        # GD-004: real Project 9 Doubao responses with minor trailing glitches
        raw1 = '{"items": [{"id": "P1:P1-Q2-3", "transcription": "", "is_blank": true, "uncertain": false}, {"id": "P1:P1-Q3-1", "transcription": "B", "is_blank": false, "uncertain": false}.answer here.'
        obj1 = engine.parse_json(raw1, {'finish_reason': 'stop'})
        self.assertEqual([x['id'] for x in obj1['items']], ['P1:P1-Q2-3', 'P1:P1-Q3-1'])

        raw2 = '{"items": [{"id": "P1:P1-Q3-2", "transcription": "A", "is_blank": false, "uncertain": false}]]'
        obj2 = engine.parse_json(raw2, {'finish_reason': 'stop'})
        self.assertEqual([x['id'] for x in obj2['items']], ['P1:P1-Q3-2'])

    def test_doubao_enables_json_object_response_format(self):
        response = io.BytesIO(json.dumps({'choices': [{'message': {'content': '{"ok":true}'}, 'finish_reason': 'stop'}]}).encode())
        response.status = 200; response.headers = {'Content-Type': 'application/json'}
        config = {'url': 'https://ark.cn-beijing.volces.com/api/v3', 'key': 'test', 'model': 'doubao-seed-2-0-mini-260428', 'provider': 'Doubao Seed 2.0 mini', 'stream': False}
        with patch('core.engine.urllib.request.build_opener') as opener:
            opener.return_value.open.return_value = response
            raw, rec = engine._call_model_network(config, 'test', [])
            body = json.loads(opener.return_value.open.call_args.args[0].data)
        self.assertEqual(body['response_format'], {'type': 'json_object'})


if __name__ == '__main__':
    unittest.main()
