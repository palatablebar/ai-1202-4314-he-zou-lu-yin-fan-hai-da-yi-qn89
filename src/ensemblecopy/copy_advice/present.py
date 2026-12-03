from collections import Counter

from ..pagination import build_block


def delivery_view(selected, position):
    ref = selected.hit.row
    ranking = {'rank':position,'score':round(selected.value,6),'reason':selected.reason}
    contract = {'key':ref['key'],'group':ref['group'],'label':ref['label'],'revision':ref['revision'],'until':ref['closes']}
    provenance = {'details':dict(selected.details),'sources':list(selected.hit.routes),'matched':list(selected.hit.overlap)}
    return contract | ranking | provenance


def compile_result(frame, query, retrieved, decided, ledger=None):
    offered = len(decided.allowed)
    prior_cited = ledger.cited if ledger is not None else ()
    # 同问续查：已经出具过引文的约定编号不再进入本页；不使用偏移量，
    # 因此排位随新公开事件变化也不会跳过尚未翻到的旧约定。
    pageable = [choice for choice in decided.allowed
                if choice.hit.row['key'] not in prior_cited]
    kept = min(len(pageable),frame.size)
    slices = [(choice,index) for index,choice in enumerate(pageable,1) if index<=kept]
    output = [delivery_view(choice,rating) for choice,rating in slices]
    withheld = Counter()
    for violation in decided.withheld:
        withheld.update([violation.reason])
    assessed = len(retrieved.hits)
    if assessed != offered+sum(withheld.values()):
        raise RuntimeError('result ledger differs from the reviewed shortlist')
    indicators = {concept:False for concept in query.positive}
    for document in output:
        for term in document['matched']:
            if term in indicators:
                indicators[term] = True
    coverage = sum(indicators.values())/len(indicators) if indicators else 0
    metrics = dict(rendered=kept,eligible=offered,withheld=len(decided.withheld),
                   considered=assessed,indexed=retrieved.pool_size,query_coverage=coverage)
    delivered = tuple(document['key'] for document in output)
    remaining = len(pageable)-kept
    page_meta = {'delivered':delivered,'remaining':remaining,'has_more':remaining>0}
    return output,withheld,metrics,page_meta


from collections import Counter
from dataclasses import asdict

from .contracts import Receipt
from ..primitives import Problem


def render(frame, terms, retrieval, policy, ledger=None):
    if terms.edition != policy.edition or retrieval.edition != terms.edition:
        raise Problem('RECEIPT_VERSION_MISMATCH', status=409)
    entries, reasons, metrics, page_meta = compile_result(frame, terms, retrieval, policy, ledger)
    pagination, _next_ledger = build_block(
        frame, ledger, page_meta['delivered'], page_meta['remaining'], page_meta['has_more'])
    receipt = {'status':'matched' if entries else 'insufficient_evidence', 'operation':'ask-recording',
               'rows':entries, 'metrics':metrics, 'filters':dict(sorted(reasons.items())),
               'query':{'effective':terms.changed,'follows_context':terms.carried,
                        'changes':[asdict(span) for span in terms.rewrites]},
               'pagination':pagination,
               'business_checks':policy.review,'retrieval_paths':retrieval.route_counts, 'versions':{'terms':terms.edition,'index':retrieval.edition,
                   'policy':policy.edition,'receipt':policy.edition},
               'business_result':operational_view(entries,reasons,terms), 'copy_authorization': copy_authorization(entries,metrics)}
    # 分页标量同时在响应顶层给出，便于调用方按常见游标协议续查。
    receipt.update({'page':pagination['page'], 'page_size':pagination['page_size'],
                   'has_more':pagination['has_more'], 'cursor':pagination['next_cursor'],
                   'page_token':pagination['page_token'], 'next_cursor':pagination['next_cursor']})
    return Receipt(policy.edition, terms.stamp, policy.signal_head, frame.request, receipt)


def operational_view(rows, suppressed, query):
    citations, revisions = [], {}
    for doc in rows:
        revisions[doc['key']] = doc['revision']
        for passage in doc['details'].get('citations',()):
            citations.append(passage)
    return {'answer': '\n'.join(quote['text'] for quote in citations) or None,
            'citations':citations,'cited_revisions':revisions,'has_evidence':bool(citations)}


def copy_authorization(rows, stat):
    issued = tuple(row for row in rows if row['revision'] > 0)
    maximum_citation_count = sum(len(line['details'].get('citations',())) for line in issued)
    scoped = {}
    for delivered in issued:
        bucket = delivered['group']
        row = {'record':delivered['key'], 'revision':delivered['revision'], 'reason':delivered['reason']}
        scoped.setdefault(bucket,[]).append(row)
    return {'maximum_citation_count':maximum_citation_count,'issued_by_group':scoped,'omitted_candidates':stat['eligible']-stat['rendered']}
