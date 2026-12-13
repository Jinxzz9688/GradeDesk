"""Text-only Qwen OCR, limited to carefully isolated short-answer re-reads."""
import re
import unicodedata

OCR_MODELS=('qwen-vl-ocr','qwen3.5-ocr')
OCR_URL='https://dashscope.aliyuncs.com/compatible-mode/v1'
PROMPT=('逐字转录图中清楚可辨且未划掉的手写内容。保留大小写与拼写错误，不补全、不纠正。'
        '只输出转录的纯文字，不要解释。看不清、有涂改或有多个可能答案就只输出 ?。')


def read_text(config,image,record,prompt=PROMPT):
    from core.engine import call_model
    from core.model_response import check_response
    text,rec=call_model(config,prompt,[image])
    rec['stage']='手写 OCR 复读' if prompt==PROMPT else 'OCR连接读图测试'
    record(rec)
    check_response(rec)
    return unicodedata.normalize('NFKC',text).strip()


def reread(config,images,descs,evidence,modes,strict,record,*,owned_ids=()):
    profile=config.get('_ocr')
    if not profile or profile.get('_failed'):return {}
    from core.marks import valid_box
    from core.spending import SpendingStop
    reader={**{k:v for k,v in config.items() if k.startswith('_privacy_')},**profile,'_plain_ocr':True,'max_output_tokens':512,'stream':False,
            '_meter':config.setdefault('_meter',{'calls':0,'tokens':0}),
            '_cache':config.setdefault('_cache',{}),'_cache_write':config.get('_cache_write'),
            '_progress':config.get('_progress',lambda _:None),'max_calls':config.get('max_calls',20),
            'token_stop':config.get('token_stop',100000)}
    out={}
    for item,image in zip(descs,images):
        key=item['id'];mode=modes.get(key)
        ink=evidence.get(key,{})
        if ink.get('ink_state')!='ink' or not valid_box(ink.get('ink_bbox')):continue
        if not ((mode=='glyph' and image.get('tag','').startswith('已去掉印刷')) or
                (mode=='line' and strict and image.get('tag','').startswith('已去掉印刷'))):continue
        try:txt=read_text(reader,image,record)
        except SpendingStop:raise
        except (ValueError,OSError,RuntimeError):
            profile['_failed']=True
            break  # preserve normal re-review after an OCR service error
        match=r'[A-Za-z][A-Za-z’\'-]{0,25}' if strict else r'[A-Za-z]'
        if not re.fullmatch(match,txt):continue
        out[key]={'id':key,'transcription':txt,'literal_chars':list(txt),'uncertain':False,
                  'is_blank':False,'answer_bbox':item.get('ink_hint_in_crop') if key in owned_ids else None,
                  'note':'Qwen OCR 按原字迹复读'}
    return out
