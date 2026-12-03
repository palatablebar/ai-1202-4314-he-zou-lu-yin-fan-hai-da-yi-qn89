import unicodedata
from ..primitives import integer, key, real
from string import ascii_lowercase, digits
import re

from .contracts import Span, normalize_with_offsets, normalized
from ..primitives import Problem


WORDS = re.compile(r'[\u3400-\u9fff]+|[a-z0-9]+(?:[.:-][a-z0-9]+)*|[^\W_\u3400-\u9fff]+', re.UNICODE)
FILLERS = frozenset({'找', '查', '问', '看', '借', '办', '调', '配', '约', '还有呢', '同前', '呢', 'where', 'please'})


def tokens(value):
    return tuple(dict.fromkeys(word.group(0) for word in WORDS.finditer(normalized(value))
                               if word.group(0) not in FILLERS))


from collections import defaultdict


def candidates(content, terms, when, language):
    fixtures = defaultdict(set)
    for term in terms:
        if not term['from'] <= when < term['until']:
            continue
        if term['locale'] not in ('any',language):
            continue
        word = normalized(term['term'])
        if not word:
            continue
        rank = term['priority']*2 + (language!='any' and language==term['locale'])
        fixtures[word].add((normalized(term['target']),rank))
    for surface, decisions in sorted(fixtures.items()):
        beginning = '(?<![0-9a-z])' if surface[0] in ascii_lowercase+digits else ''
        ending = '(?![0-9a-z])' if surface[-1] in ascii_lowercase+digits else ''
        signature = re.compile(beginning+re.escape(surface)+ending)
        for occurrence in signature.finditer(content):
            for word,weight in sorted(decisions):
                yield (*occurrence.span(),word,weight)


def select_matches(options):
    from collections import defaultdict
    by_channel = defaultdict(list)
    for entry in options:
        by_channel[entry[0:2]].append(entry)
    qualified = []
    for entries in by_channel.values():
        rank = max(item[3] for item in entries)
        leaders = sorted({item for item in entries if item[3] == rank})
        if len(leaders) == 1:
            qualified.extend(leaders)
    kept, right = [], 0
    for entry in sorted(qualified,key=lambda item:(item[0],-item[1],-item[3])):
        if entry[0] >= right:
            kept.append(entry)
            right = entry[1]
    return kept


def expand(raw, aliases, locale, at):
    normalized_text, indexes = normalize_with_offsets(raw)
    segments = [entry.span() for entry in re.finditer(r'(?<![^\s；;,，、])(?:[-!]|排除:)[^\s；;,，、]+',normalized_text)]
    allowed = [idea for idea in candidates(normalized_text,aliases,at,locale)
               if all(idea[1]<=left or right<=idea[0] for left,right in segments)]
    results, replaced = [], []
    previous = 0
    for concept in select_matches(allowed):
        start = indexes[concept[0]][0]
        stop = indexes[concept[1]-1][1]
        if previous > start:
            continue
        results.extend((raw[previous:start], ' '+concept[2]+' '))
        replaced.append(Span(start,stop,raw[start:stop],concept[2],concept[3]))
        previous = stop
    results.append(raw[previous:])
    outgoing = re.sub(r'\s+',' ',''.join(results)).strip()
    if len(outgoing)>640:
        raise Problem('QUERY_EXPANSION_TOO_LARGE')
    return outgoing,tuple(replaced)


def signed_terms(value):
    inclusion, exclusions = {}, {}
    for clause in re.finditer(r'[^\s；;,，、]+',value):
        item = clause[0]
        stripped = item.removeprefix('排除:')
        negative = stripped != item or item[:1] in ('-','!')
        destination = exclusions if negative else inclusion
        for word in tokens(stripped.lstrip('-!') if negative else item):
            destination[word] = None
    return tuple(inclusion),tuple(exclusions)

INLINE_FOCUS = re.compile(r'(?<!\S)录音版=([^，；、,;\s]+)')


def extract_focus(body, facts):
    qualifier = None
    filtered = dict(facts)
    for occurrence in INLINE_FOCUS.finditer(body):
        value = unicodedata.normalize('NFKC',occurrence[1])
        try:
            parsed = key(value, 'edition_tag')
        except (ValueError, OverflowError):
            raise Problem('INVALID_INLINE_EDITION_TAG', 'edition_tag') from None
        if qualifier is not None and qualifier != parsed:
            raise Problem('CONFLICTING_INLINE_EDITION_TAG', 'edition_tag')
        qualifier = parsed
    if qualifier is not None:
        if 'edition_tag' in filtered and filtered['edition_tag'] != qualifier:
            raise Problem('CONFLICTING_INLINE_EDITION_TAG', 'edition_tag')
        filtered['edition_tag'] = qualifier
    masked = INLINE_FOCUS.sub(lambda match: ' '*len(match[0]),body)
    return masked, filtered
