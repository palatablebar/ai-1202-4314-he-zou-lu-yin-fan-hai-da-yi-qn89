"""同问续查的整轮翻页台账。

一轮（round）指同一身份围绕同一录音版问题的连续查阅：首页是普通查询，
后续页通过既有的 ``follows`` 指向上一页请求，或携带本模块签发的
不透明 ``cursor`` 续查。台账只记录本轮已经出具引文的约定编号与页码，
配合“每页读取当前目录、词典与授权”的检索路径：

* 不冻结首版顺序——中途新公开的约定在后续页的当前候选集中自然出现；
* 不使用偏移量重排——已引编号由台账剔除，排位漂移不会跳过旧约定或
  造成重复；
* 收权、撤回或转为内部留档的约定在进入似然比召回之前即被剔除，
  不参与召回、打分与排位。
"""

from dataclasses import dataclass
import base64
import json

from .agreement_passages.contracts import visible_listing
from .primitives import Problem


CURSOR_VERSION = 1
CURSOR_LIMIT = 4096


@dataclass(frozen=True)
class ThreadLedger:
    """一轮中已经交付的进度。

    ``page`` 是最近一次已交付页的页码（首页为 1）；``cited`` 按交付
    顺序保存已经出现过的约定 ``key``。
    """

    root: str
    page: int
    cited: tuple[str, ...] = ()

    @property
    def next_page(self) -> int:
        return self.page + 1


def encode_cursor(root, page, cited):
    payload = json.dumps(
        {'v': CURSOR_VERSION, 'r': root, 'p': page, 'c': list(cited)},
        sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return base64.urlsafe_b64encode(payload.encode('utf-8')).decode('ascii').rstrip('=')


def decode_cursor(token):
    if not isinstance(token, str) or not token or len(token) > CURSOR_LIMIT:
        raise Problem('INVALID_CURSOR', 'cursor', 400)
    try:
        padded = token + '=' * (-len(token) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode('ascii')).decode('utf-8'))
        if data.get('v') != CURSOR_VERSION:
            raise ValueError('cursor version')
        root, page, cited = data['r'], data['p'], data['c']
        if (not isinstance(root, str) or not root
                or isinstance(page, bool) or not isinstance(page, int) or page < 0
                or not isinstance(cited, list)
                or not all(isinstance(item, str) for item in cited)):
            raise ValueError('cursor shape')
        return ThreadLedger(root, page, tuple(cited))
    except Problem:
        raise
    except (ValueError, KeyError, TypeError):
        raise Problem('INVALID_CURSOR', 'cursor', 400) from None


def cumulative_cited(prior, delivered):
    return tuple(dict.fromkeys((*prior, *delivered)))


def build_block(frame, ledger, delivered_keys, remaining, has_more):
    """组装响应中的 ``pagination`` 块并返回新台账。"""
    prior = ledger.cited if ledger is not None else ()
    page = ledger.next_page if ledger is not None else 1
    root = ledger.root if ledger is not None else frame.request
    cited = cumulative_cited(prior, delivered_keys)
    block = {
        'thread': root,
        'page': page,
        'page_size': frame.size,
        'returned': len(delivered_keys),
        'cited_keys': list(cited),
        'cited_count': len(cited),
        'remaining': remaining,
        'has_more': has_more,
        # 下一页应把当前请求作为 follows 目标；使用 cursor 时则回传 next_cursor。
        'next_follows': frame.request,
        'next_request': frame.request,
        'page_token': encode_cursor(root, page, cited) if has_more else None,
        'next_cursor': encode_cursor(root, page, cited) if has_more else None,
    }
    return block, ThreadLedger(root, page, cited)


def round_rows(edition, frame, live, ledger, requirements):
    """选出本轮允许进入似然比召回与排位的原始行。

    依次应用：本轮已引编号去重、可见性（市场、左闭右开窗口、受众与
    线上事件）、以及本次查询的业务契约（乐手声部、保管人、录音版、
    生效时刻、版次、不得为内部留档）。任一条件不满足的旧候选即刻失效，
    不会出现在倒排集合、似然比分数或融合排位中。
    """
    cited = set(ledger.cited)
    rows = []
    for name in sorted(edition.rows):
        row = edition.rows[name]
        if row['key'] in cited:
            continue
        if not visible_listing(row, frame.actor, frame.at, live.states.get(name)):
            continue
        fields = row['fields']
        if requirements.part not in fields.get('roster', ()):
            continue
        if requirements.custodian != fields.get('custodian'):
            continue
        if requirements.edition_tag != fields.get('edition_tag'):
            continue
        if int(fields.get('release_at', 0)) > frame.at:
            continue
        if requirements.requested_take != fields.get('take'):
            continue
        if fields.get('copy_mode') == 'internal':
            continue
        rows.append(row)
    return rows
