"""English curriculum metadata shared by answer generation and archives."""
import re
import unicodedata

GRADE_BANDS = ('一级(3-4年级)', '二级(5-6年级)', '三级(7-9年级)')
DOMAINS = ('语音拼读', '词汇运用', '语法结构', '语篇理解', '语用交际', '书面表达')
LEVELS = ('L1_学习理解', 'L2_应用实践', 'L3_迁移创新')
THEMES = ('人与自我', '人与社会', '人与自然')
COMPETENCIES = (
    '语言能力-感知与积累', '语言能力-习得与建构', '语言能力-表达与交流',
    '思维品质-观察与辨析', '思维品质-归纳与推断', '思维品质-批判与创新',
    '文化意识-比较与判断', '文化意识-调适与沟通', '文化意识-感悟与内化',
    '学习能力-乐学与善学', '学习能力-选择与调整', '学习能力-合作与探究',
)
TAG_CHOICES = dict(grade_band=GRADE_BANDS, competency=COMPETENCIES, skill_domain=DOMAINS,
                   sub_skill=(), cognitive_level=LEVELS, theme=THEMES)
TAG_LABELS = dict(zip(TAG_CHOICES,('学段','核心素养','能力维度','具体考点','认知层次','主题')))
CANONICAL_SUFFIXES = {
    'past_simple_irregular': ('irregular_past','irregular_verbs_past','simple_past_irregular','past_tense_irregular'),
    'past_simple_regular': ('regular_past','simple_past_regular','past_tense_regular'),
    'noun_plural': ('plural_nouns','noun_singular_plural','singular_plural'),
    'comparative_adjectives': ('adjective_comparative','comparative_degree'),
    'superlative_adjectives': ('adjective_superlative','superlative_degree'),
    'cause_effect': ('cause_and_effect','cause_effect_inference'),
    'detail_retrieval': ('detail_extraction','literal_detail'),
}
ALIASES = {alias:canonical for canonical,aliases in CANONICAL_SUFFIXES.items() for alias in aliases}
ATOM_PREFIX = dict(word_spelling='word', grammar_point='grammar', phrase_pragmatics='phrase', reading_clue='clue')


def tidy(value, limit):
    return ' '.join(value.split())[:limit] if isinstance(value, str) else ''


def canonical_word(value):
    if not isinstance(value, str):
        return ''
    word = unicodedata.normalize('NFKC', value).strip().lower().replace('’', "'")
    return word if re.fullmatch(r"[a-z]+(?:[-'][a-z]+)*", word) else ''


def normalize_tags(value):
    if not isinstance(value, dict):
        return {}
    tags = {}
    for key, choices in TAG_CHOICES.items():
        item = tidy(value.get(key), 36)
        if key == 'grade_band':
            item = item.translate(str.maketrans('（）–～','()--'))
        if item and (not choices or item in choices):
            tags[key] = item
    return tags


def normalize_atoms(value):
    if not isinstance(value, list):
        return []
    result = []
    seen = set()
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get('atom_type'), str):
            continue
        kind = item['atom_type']
        prefix = ATOM_PREFIX.get(kind)
        target = canonical_word(item.get('target_word'))
        key = unicodedata.normalize('NFKC', tidy(item.get('atom_key'), 84)).lower()
        suffix = re.sub(r'[\s-]+', '_', key.split(':')[-1])
        if kind == 'word_spelling' and target:
            suffix = target.replace('-', '_').replace("'", '_')
        if kind in ('grammar_point','reading_clue'):
            suffix=ALIASES.get(suffix,suffix)
        if not prefix or not re.fullmatch(r'[a-z][a-z0-9]*(?:_[a-z0-9]+)*', suffix):
            continue
        key = f'{prefix}:{suffix}'
        if key in seen:
            continue
        seen.add(key)
        traps = item.get('distractor_traps')
        traps = {k.strip().upper(): tidy(v,48) for k,v in traps.items()
                 if isinstance(k,str) and re.fullmatch('[A-Za-z]',k.strip()) and tidy(v,48)} if isinstance(traps,dict) else {}
        entry = dict(atom_type=kind, atom_key=key, label=tidy(item.get('label'),16) or suffix[:16],
                     target_word=target, distractor_traps=traps)
        hint = tidy(item.get('dictation_hint'), 48)
        if hint and re.search(r'[\u3400-\u9fff]', hint):
            entry['dictation_hint'] = hint
        result.append(entry)
        if len(result) == 6:
            break
    return result


def question_metadata(value):
    result = {}
    if 'curriculum_tags' in value:
        result['curriculum_tags'] = normalize_tags(value['curriculum_tags'])
    if isinstance(value.get('knowledge_atoms'), list):
        result['knowledge_atoms'] = normalize_atoms(value['knowledge_atoms'])
    return result


def needs_tags(question):
    return (len(normalize_tags(question.get('curriculum_tags'))) < len(TAG_CHOICES)
            or not isinstance(question.get('knowledge_atoms'), list))


TAG_PROMPT = f"""
英语题同时输出 curriculum_tags 与 knowledge_atoms，其他学科省略两字段。
依据义务教育英语课程标准（2022年版），grade_band 选 {' / '.join(GRADE_BANDS)}，学段不明时选二级。
competency 选 {' / '.join(COMPETENCIES)}。skill_domain 选 {' / '.join(DOMAINS)}。sub_skill 填具体考点。
cognitive_level 选 {' / '.join(LEVELS)}。theme 选 {' / '.join(THEMES)}。
knowledge_atoms 数组只列本题直接考查的考点，可为空。每项含 atom_type、atom_key、label、target_word、distractor_traps。
类型与键前缀：word_spelling/word、grammar_point/grammar、phrase_pragmatics/phrase、reading_clue/clue。
键用小写英文蛇形，如 word:bridge、grammar:past_simple_irregular、phrase:look_at、clue:cause_effect，同一考点复用键。
词形优先 grammar:comparative_adjectives、grammar:superlative_adjectives、grammar:noun_plural。语篇优先 clue:detail_retrieval 或 clue:cause_effect。
label 不超16字。拼写或词形的 target_word 填标准词，其余留空。拼写可填中文释义 dictation_hint，不写英语答案。
只填确知的错选项原因，例如 distractor_traps={{"A":"误用动词原形"}}。
"""
