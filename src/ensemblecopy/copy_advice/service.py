from collections import Counter

from .present import render
from ..pagination import ThreadLedger, decode_cursor
from ..primitives import Problem, decode, fingerprint, stable


def stored(connection, owner, request):
    item = connection.execute('SELECT * FROM served_requests WHERE owner=? AND request_id=?', (owner,request)).fetchone()
    if item is None:
        return None
    return {'edition':item['edition'],'signal_head':item['signal_head'],
            'question':item['question'],'input_stamp':item['input_stamp'],'result':decode(item['response'])}


def guard(connection, owner, request, message):
    key = fingerprint(message)
    old = stored(connection, owner, request)
    if old and old['input_stamp'] != key:
        raise Problem('REQUEST_ID_CONFLICT','request',409)
    return old,key


def issue(connection, original, owner, stamp, frame, terms, retrieval, policy, ledger=None):
    receipt = render(frame,terms,retrieval,policy,ledger)
    response = receipt.summary()
    payload = stable(response)
    if original and payload == stable(original['result']):
        return response
    connection.execute('''INSERT INTO served_requests VALUES (?,?,?,?,?,?,?)
                       ON CONFLICT(owner, request_id) DO UPDATE SET edition=excluded.edition,
                       signal_head=excluded.signal_head, question=excluded.question,response=excluded.response''',
                       (owner,frame.request,stamp,receipt.edition,receipt.signal_head,terms.original,payload))
    return response


def thread_ledger(connection, owner, frame):
    """恢复同问续查的整轮台账。

    显式 ``cursor`` 自带台账；否则沿 ``follows`` 读取上一页已持久化的
    ``pagination`` 块（其中累计了本轮全部已引编号）。上一页缺失时返回
    None，由查询对话层按 UNKNOWN_PREVIOUS_REQUEST 处理。
    """
    if frame.cursor is not None:
        return decode_cursor(frame.cursor)
    if frame.follows is None:
        return None
    item = stored(connection, owner, frame.follows)
    if item is None:
        return None
    block = item['result'].get('pagination') or {}
    cited = block.get('cited_keys')
    if block.get('thread') and isinstance(cited, list):
        try:
            page = int(block.get('page', 1))
        except (TypeError, ValueError):
            page = 1
        return ThreadLedger(str(block['thread']), page, tuple(str(key) for key in cited))
    return ThreadLedger(frame.follows, 1, tuple(row['key'] for row in item['result'].get('rows', ())))


def previous(connection, actor, follows):
    if follows is None:
        return None
    line = stored(connection, actor, follows)
    if line is None:
        return None
    return {'edition':line['edition'],'question':line['question']}


def reconcile(connection, capacity=150):
    recent = connection.execute("SELECT response FROM served_requests ORDER BY rowid DESC LIMIT ?",(capacity,))
    receipts = tuple(decode(row[0]) for row in recent)
    reasons = Counter()
    for receipt in receipts:
        counts = receipt['metrics']
        if counts['considered'] != counts['eligible'] + counts['withheld']:
            raise RuntimeError('stored disposition does not reconcile')
        reasons.update(receipt['filters'])
    return {'recent_receipts':len(receipts),'outcomes':dict(Counter(r['status'] for r in receipts)),
            'by_edition':dict(Counter(str(r['edition']) for r in receipts)),
            'observed_signal_head':max((r['signal_head'] for r in receipts),default=0),
            'uncovered':sum(not r['metrics']['query_coverage'] for r in receipts),
            'reason_totals':dict(reasons),'copy_authorization':inspect_copy_advice(receipts)}


def inspect_copy_advice(answers):
    from collections import Counter

    signing_window, pass_by_take = {}, Counter()
    withheld_followups = 0
    for advice in answers:
        withheld_followups += not advice['rows'] and advice['query']['follows_context']
        for agreement in advice['rows']:
            legal = agreement['details']
            pass_by_take[legal['take']] += 1
            for passage in legal['citations']:
                edition = passage['tagged_edition']
                window = signing_window.setdefault(edition, {'sources': set(), 'contacts': set()})
                window['sources'].add((passage['source'],passage['revision']))
                window['contacts'].add(legal['custodian'])
    evidence = {edition: {'contacts':sorted(status['contacts']), 'cited_sources':len(status['sources'])}
                for edition,status in sorted(signing_window.items())}
    return {'authorized_copies_by_take': dict(pass_by_take), 'cited_signing_records': evidence,
            'followups_without_permission_evidence': withheld_followups}
