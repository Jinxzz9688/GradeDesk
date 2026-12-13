"""OpenAI-compatible JSON / SSE decoding. Never treat a partial reply as usable."""
import json
import time


def request_options(config):
    value = config.get('max_output_tokens', '自动')
    stream = bool(config.get('stream', config.get('provider', '').startswith('Qwen')))
    options = {'stream': stream}
    if value in (None, '', '自动', 'auto'):
        # Keep the known Qwen 3.8-27B capacity for backward compatibility.
        # JSON Mode is added separately by engine.py; streaming remains supported.
        if config.get('model', '').strip().lower() == 'qwen3.8-27b':
            options['max_tokens'] = 131072
    else:
        limit = int(value)
        if not 512 <= limit <= 131072:
            raise ValueError('高级输出上限应为512至131072，或填写“自动”；还需符合当前模型限制')
        options['max_tokens'] = limit
    return options


def consume_json(payload, record):
    if not isinstance(payload, dict) or payload.get('error'):
        raise ValueError('接口返回错误对象，不是模型答案')
    choices = payload.get('choices') or []
    if not choices or not isinstance(choices[0], dict):
        raise ValueError('接口未返回choices，协议格式不兼容')
    choice = choices[0]
    output = (choice.get('message') or {}).get('content')
    if not isinstance(output, str):
        raise ValueError('接口未返回文本答案')
    record.update(output=output, finish_reason=choice.get('finish_reason'),
                  response_id=payload.get('id'), usage=payload.get('usage') or {})


def consume_stream(response, record, progress=lambda text: None):
    """Keep partial content and usage in record, including on read/decode failures."""
    data_lines = []
    last_progress = 0
    record['stream_complete'] = False

    def event():
        nonlocal last_progress
        if not data_lines:
            return False
        data = '\n'.join(data_lines)
        data_lines.clear()
        if data.strip() == '[DONE]':
            record['stream_complete'] = True
            return True
        try:
            chunk = json.loads(data)
        except (ValueError, TypeError):
            raise ValueError('流式响应含无效JSON数据块') from None
        if not isinstance(chunk, dict) or chunk.get('error'):
            raise ValueError('接口在生成途中返回错误')
        if chunk.get('id'):
            record['response_id'] = chunk['id']
        if isinstance(chunk.get('usage'), dict):
            record['usage'] = chunk['usage']
        for choice in chunk.get('choices') or []:
            if choice.get('index', 0) != 0:
                continue
            if choice.get('finish_reason'):
                record['finish_reason'] = choice['finish_reason']
            delta = choice.get('delta') or {}
            content = delta.get('content')
            if content is not None and not isinstance(content, str):
                raise ValueError('流式答案不是文本格式')
            record['output'] += content or ''
            # Reasoning is not the JSON answer; count only, do not concatenate.
            record['reasoning_characters'] = record.get('reasoning_characters', 0) + len(delta.get('reasoning_content') or '')
        now = time.monotonic()
        if now - last_progress >= 1:
            progress(f"模型正在返回：已收到{len(record['output'])}字（不是token用量）")
            last_progress = now
        return False

    for raw_line in response:
        line = raw_line.decode('utf-8').rstrip('\r\n')
        if not line:
            if event():
                break
        elif line.startswith('data:'):
            data_lines.append(line[5:].lstrip())
    else:
        event()  # tolerate a final event without its trailing blank line
    if not record['stream_complete']:
        raise ValueError('流式接收提前结束，未收到结束信号；不能把部分答案用于批改')
    if not record.get('finish_reason'):
        raise ValueError('流式响应缺少finish_reason，无法确认答案完整')


def check_response(record):
    if not record:
        return
    if record.get('error'):
        raise ValueError(record['error'])
    reason = record.get('finish_reason')
    if reason == 'length':
        limit = record.get('max_tokens', '服务商默认')
        raise ValueError(f'模型输出被截断（finish_reason=length，单次输出上限{limit} tokens）。'
                         '这不是连接失败。部分输出和用量已保留在调用记录；未自动重试。'
                         '已停止使用不完整结果。请导出诊断记录检查服务端限制或异常重复输出，不要连续重复调用。')
    if reason not in (None, 'stop'):
        raise ValueError(f'模型未正常完成（finish_reason={reason}），结果不用于批改；请查看调用记录。')
