from collections import Counter, defaultdict
from math import log1p
import re
import unicodedata


UNIT = re.compile(r'[\u3400-\u9fff]+|[^\W_]+', re.UNICODE)


def searchable(value):
    return unicodedata.normalize('NFKC', value).casefold()


def fragments(value):
    bits = []
    for word in UNIT.findall(searchable(value)):
        bits.append(word)
        if all('\u3400' <= ch <= '\u9fff' for ch in word):
            bits.extend(word[i:i+2] for i in range(len(word) - 1))
    return bits


from math import atan, log, pi


class Postings:
    def __init__(self, rows):
        self.documents, self.display, self.tags = {}, {}, {}
        self.language_models = {}
        self.collection = Counter()
        self.token_total = 0
        for supplied in rows:
            ref = supplied['key']
            headline = searchable(supplied['label'])
            content = searchable(supplied['body'])
            classifications = tuple(searchable(term) for term in supplied['tags'])
            self.documents[ref] = supplied
            self.display[ref] = headline,content
            self.tags[ref] = classifications
            distribution = Counter(fragments(content))
            distribution.update(fragments(headline)*3)
            for noun in classifications:
                distribution.update(fragments(noun)*2)
            mass = sum(distribution.values())
            self.language_models[ref] = (mass,distribution)
            self.collection.update(distribution)
            self.token_total += mass

    def lexical(self, terms, eligible):
        lexicon = sorted({symbol for phrase in terms for symbol in fragments(phrase) if symbol in self.collection})
        if len(lexicon) == 0:
            return {}
        prior = {symbol:self.collection[symbol]/self.token_total for symbol in lexicon}
        weights = {}
        for candidate in eligible:
            length, distribution = self.language_models[candidate]
            if all(distribution[token] == 0 for token in lexicon):
                continue
            # Score the log-likelihood ratio against the background model.
            log_odds = 0.0
            strength = 40.0
            for token in lexicon:
                upper = distribution[token] + strength*prior[token]
                lower = (length+strength)*prior[token]
                log_odds += log(upper/lower)
            weights[candidate] = 0.5 + atan(log_odds)/pi
        return weights

    def eligible(self, negative):
        denied = {name for name, fields in self.display.items()
                  if any(any(term in field for field in (*fields, *self.tags[name])) for term in negative)}
        return self.documents.keys() - denied

    def matched(self, name, terms):
        title, detail = self.display[name]
        return tuple(term for term in terms if term in title or term in detail or term in self.tags[name])

    def secondary(self, terms, eligible):
        def shingles(text):
            return {piece for piece in fragments(text) if len(piece)==2}
        requested = set().union(*(shingles(term) for term in terms))
        if not requested:
            return {}
        measure = {}
        for name in eligible:
            label, body = self.display[name]
            target = shingles(' '.join((label, *self.tags[name])))
            common = requested & target
            if common:
                measure[name] = len(common)/len(requested|target)
            elif any(term in body for term in terms):
                measure[name] = 0.05
        return measure


def rank_fuse(channels, cap):
    ledger = defaultdict(list)
    for label, raw in channels.items():
        ranked = sorted((name for name in raw if raw[name] > 0), key=lambda name: (-raw[name], name))
        for rank, name in enumerate(ranked[:cap], 1):
            ledger[name].append((label, 1.0 / (28 + rank)))
    return {name: (sum(score for _, score in evidence), tuple(lane for lane, _ in evidence))
            for name, evidence in ledger.items()}


from collections import defaultdict


def domain_lane(postings, intent, candidates):
    anchors = {}
    request = intent.facts.get('edition_tag')
    key_phrase = searchable(str(request)) if request is not None else ''
    wanted = {part for term in intent.positive for part in fragments(term)}
    for identifier in sorted(candidates):
        records = postings.documents[identifier]['fields']
        attributes = tuple(records[name] for name in ('edition_tag', 'roster', 'take'))
        displayed = ' '.join(str(value) for attribute in attributes
                             for value in (attribute if isinstance(attribute,list) else (attribute,)))
        evidence = set(fragments(displayed))
        common = evidence & wanted
        if common or key_phrase and key_phrase in evidence:
            relevance = len(common)/max(1,len(wanted))
            anchors[identifier] = relevance + (2 if key_phrase in evidence else 0)
    return anchors
