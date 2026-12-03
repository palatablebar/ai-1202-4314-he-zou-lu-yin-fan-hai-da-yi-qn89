from ..primitives import Problem
import re

from .contracts import allow, refuse


def select_sections(description, tokens, maximum):
    scored = []
    for line in re.finditer(r'[^。\n]+(?:。|$)', description):
        passage = line.group()
        locations = {term: passage.casefold().find(term) for term in tokens}
        found = [index for index in locations.values() if index >= 0]
        if not found:
            continue
        width = max(found)-min(found)+1
        scored.append(((-len(found), width, line.start()), line))
    chosen = sorted(scored, key=lambda pair: pair[0])[:maximum]
    return [{'start': line.start(), 'end': line.end(), 'text': line.group()} for _,line in chosen]


def evaluate(hits, request, frame, states, intent):
    eligible, uncovered = [], []
    for hit in hits:
        agreement = hit.row
        conditions = agreement['fields']
        authorized = request.part in conditions['roster'] and request.custodian == conditions['custodian']
        edition_seen = conditions['edition_tag'] == request.edition_tag and conditions['release_at'] <= frame.at
        returned_take = conditions['take'] == request.requested_take
        if not authorized or not edition_seen or not returned_take or conditions['copy_mode'] == 'internal':
            uncovered.append(refuse(hit, 'RETURN_CONTRACT_UNAVAILABLE'))
            continue
        quotations = select_sections(agreement['body'], hit.overlap, request.quote_limit)
        if not quotations:
            uncovered.append(refuse(hit, 'COPY_TERM_UNSUPPORTED'))
            continue
        quote_credit = 0
        for excerpt in quotations:
            quote_credit += len(excerpt['text'])
            excerpt.update(source=agreement['key'], revision=agreement['revision'], tagged_edition=conditions['edition_tag'])
        specificity = len(hit.overlap)*10 + len(quotations) - quote_credit/1000
        eligible.append(allow(hit, 'COPY_TERMS_CITED', specificity, citations=quotations, copy_mode=conditions['copy_mode'],
                              custodian=conditions['custodian'], take=conditions['take']))
    return sorted(eligible, key=lambda row: (-row.value, -row.hit.row['revision'], row.hit.row['key'])) + uncovered


def custody_overview(results):
    custodian = {}
    for receipt in results:
        owner = receipt.details['custodian']
        custodian.setdefault(owner,[]).append(receipt.hit.row['revision'])
    return {owner:sorted(versions) for owner,versions in sorted(custodian.items())}



def performer_roster(hit, requirements, frame):
    """A return quotation accompanies an already released agreement."""
    listing = hit.row
    row = listing['fields']
    value = frame.at-row['release_at']
    return {
        'seconds_since_release': round(value, 6),
        'published_release_at': row['release_at'],
        'listing_revision': listing['revision'],
        'record_opens': listing['opens'],
        'record_closes': listing['closes'],
    }


def verify_need(self):
    if self.requested_take not in ('raw','final','rehearsal'):
        raise Problem('REQUESTED_TAKE_UNKNOWN')



def copy_disposition(requirements, confirmed, excluded):
    review = {
        'requested_take': requirements.requested_take,
        'authorized_part': requirements.part,
        'program_edition': requirements.edition_tag,
    }
    effects = {reason:0 for reason in ('RETURN_CONTRACT_UNAVAILABLE', 'COPY_TERM_UNSUPPORTED')}
    measurements = {}
    for decision in confirmed:
        part = len(decision.details.get('citations',()))
        if part is not None:
            measurements[decision.hit.row['key']] = part
    for deferred in excluded:
        restriction = deferred.reason
        if restriction in effects:
            effects[restriction] += 1
    review['dispositions'] = effects
    review['observed_citations'] = measurements
    review['material_checks_complete'] = all(item.hit.row['revision']>0 for item in confirmed)
    review['custody_overview'] = custody_overview(confirmed)
    return {'copy_request':review}
