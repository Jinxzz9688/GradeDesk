"""Transport-only fallback for an unavailable review endpoint."""
from time import monotonic


def temporary_failure(output,record):
    status=record.get('http_status')
    if isinstance(status,int) and (status in (408,429) or 500<=status<=599):
        return True
    if record.get('transport_failure') in ('等待超时','连接中断或接收失败','域名解析失败','证书/TLS连接失败'):
        return True
    if status is not None and (not isinstance(status,int) or not 200<=status<300):
        return False
    body=(output or '').lstrip('\ufeff \t\r\n').casefold()
    content_type=(record.get('content_type') or '').casefold()
    return (not body or 'text/html' in content_type
            or body.startswith(('<!doctype html','<html','<head','<body','<title>')))


def review_call(config,prompt,pages,transport):
    from core.spending import guarded_call, init_request_runtime

    fallback=config.get('_review_fallback')
    if not fallback:return guarded_call(config,prompt,pages,transport)
    init_request_runtime(config)
    endpoint=config['url'].rstrip('/').removesuffix('/chat/completions')
    lock=config['_request_lock'];cooldowns=config['_relay_cooldowns']
    with lock:
        cooling=monotonic()<cooldowns.get(endpoint,0)
    failed=None
    if not cooling:
        try:output,record=guarded_call(config,prompt,pages,transport)
        except OSError:
            output,record='',{'transport_failure':'连接中断或接收失败'}
        if not temporary_failure(output,record):return output,record
        failed={key:record[key] for key in ('http_status','transport_failure','request_number','usage','seconds')
                if key in record}
        with lock:cooldowns[endpoint]=monotonic()+25
    config.get('_progress',lambda _:None)(f'复核中转站暂不可用，已切换到百炼 {fallback["model"]}')
    route={**config,**fallback}
    route.pop('_review_fallback',None)
    output,record=guarded_call(route,prompt,pages,transport)
    record.update(fallback_from=config.get('model'),fallback_model=fallback['model'],
                  fallback_cooldown=cooling)
    if failed is not None:record['fallback_attempt']=failed
    return output,record
