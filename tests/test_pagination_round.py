"""同问续查整轮翻页：无重、无漏、中途新公开可达、失效候选即刻退出。"""

from ensemblecopy.agreement_passages import service as finder
from ensemblecopy.ensemble_scope.contracts import RequestDialogue
from ensemblecopy.pagination import ThreadLedger, round_rows
from ensemblecopy.permission_events.service import snapshot
from ensemblecopy.primitives import Problem, RequestFrame
from ensemblecopy.release_agreements.service import head
from ensemblecopy.request_dialogue.service import prepare
from tests import Workspace


BODY = '合奏录音参考副本在演出后由节目协调员返还。返还范围限当天入册的演奏者。原始分轨仍由音乐厅保管。'
WINDOW_OPEN = 1796173200
WINDOW_CLOSE = 1796205600
RELEASE_AT = 1796176300


def agreement(key, *, revision=1, take='final', copy_mode='reference',
             audience=('reader', 'reviewer'), roster=('player', 'concertmaster'),
             custodian='coordinator', edition_tag='concert-3',
             opens=WINDOW_OPEN, closes=WINDOW_CLOSE, release_at=RELEASE_AT,
             body=BODY, label=None, tags=('合奏', '录音', '返还'), group='north'):
    return {
        'key': key,
        'revision': revision,
        'label': label if label is not None else f'乐团返还约定 {key}',
        'body': body,
        'market': 'hall',
        'group': group,
        'opens': opens,
        'closes': closes,
        'audience': list(audience),
        'tags': list(tags),
        'fields': {
            'roster': list(roster),
            'edition_tag': edition_tag,
            'custodian': custodian,
            'copy_mode': copy_mode,
            'release_at': release_at,
            'take': take,
        },
    }


def internal_archive(key, revision=2):
    return agreement(key, revision=revision, copy_mode='internal', custodian='producer',
                     roster=('engineer',), take='raw',
                     body='未经发布的合奏录音分轨由监制留档。工作母带不得对外返还。',
                     tags=('合奏', '录音', '返还'))


def withdraw(key, revision):
    return {'key': key, 'revision': revision, 'withdraw': True}


class TestPaginationRound(Workspace):
    def install_rows(self, rows, batch='round-feed', *, aliases=None, expected=0, at=None):
        self.desk.stage({'batch': batch, 'rows': rows})
        return self.desk.release({'batch': batch, 'expected': expected,
                                  'aliases': self.case['aliases'] if aliases is None else aliases,
                                  'at': self.at if at is None else at})

    def page(self, request_id, *, follows=None, cursor=None, query='问 合奏母带',
             limit=2, at=None, facts=None):
        payload = {
            'at': self.at if at is None else at,
            'request': request_id,
            'query': query,
            'facts': facts or dict(self.case['normal']['facts']),
            'limit': limit,
        }
        if follows is not None:
            payload['follows'] = follows
        if cursor is not None:
            payload['cursor'] = cursor
        return self.desk.lookup(payload, self.reader)

    def next_page(self, prefix, page_no, *, limit=2, at=None):
        return self.page(f'{prefix}-p{page_no}', follows=f'{prefix}-p{page_no - 1}',
                         query='还有呢', limit=limit, at=at)

    def keys(self, page):
        return [row['key'] for row in page['rows']]

    def test_full_round_pages_are_disjoint_and_complete(self):
        prefix = 'round'
        rows = [agreement(f'{prefix}-{index:02d}') for index in range(1, 8)]
        self.install_rows(rows, batch='round-feed')
        first = self.page(f'{prefix}-p1', limit=2)
        second = self.next_page(prefix, 2, limit=2)
        third = self.next_page(prefix, 3, limit=2)
        fourth = self.next_page(prefix, 4, limit=2)
        self.assertEqual([self.keys(p) for p in (first, second, third, fourth)],
                         [['round-01', 'round-02'],
                          ['round-03', 'round-04'],
                          ['round-05', 'round-06'],
                          ['round-07']])
        self.assertFalse(fourth['pagination']['has_more'])
        terminal = self.next_page(prefix, 5, limit=2)
        self.assertEqual(terminal['rows'], [])
        self.assertFalse(terminal['pagination']['has_more'])
        self.assertEqual(terminal['status'], 'insufficient_evidence')
        flat = [key for page in (first, second, third, fourth) for key in self.keys(page)]
        self.assertEqual(len(flat), len(set(flat)))
        self.assertCountEqual(flat, {f'round-{index:02d}' for index in range(1, 8)})
        self.assertEqual([page['pagination']['page'] for page in (first, second, third, fourth)],
                         [1, 2, 3, 4])
        self.assertEqual([page['pagination']['cited_count'] for page in (first, second, third, fourth)],
                         [2, 4, 6, 7])
        self.assertTrue(all(page['pagination']['next_cursor'] for page in (first, second, third)))
        self.assertIsNone(fourth['pagination']['next_cursor'])
        self.assertTrue(all(page['query']['follows_context'] for page in (second, third, fourth)))

    def test_mid_round_publication_is_reached_on_next_page(self):
        prefix = 'mid'
        rows = [agreement(f'{prefix}-{index:02d}') for index in range(1, 5)]
        self.install_rows(rows, batch='mid-initial')
        first = self.page(f'{prefix}-p1', limit=3)
        self.assertEqual(self.keys(first), ['mid-01', 'mid-02', 'mid-03'])
        self.assertTrue(first['pagination']['has_more'])
        # 翻页中途新公开两场合规终版约定。
        self.install_rows([agreement('mid-05'), agreement('mid-06')],
                          batch='mid-open', expected=1, at=self.at + 15)
        second = self.next_page(prefix, 2, limit=3, at=self.at + 20)
        self.assertEqual(second['versions']['index'], 2)
        self.assertEqual(self.keys(second), ['mid-04', 'mid-05', 'mid-06'])
        self.assertFalse(second['pagination']['has_more'])
        flat = self.keys(first) + self.keys(second)
        self.assertEqual(len(flat), len(set(flat)))
        self.assertCountEqual(flat, {f'mid-{index:02d}' for index in range(1, 7)})

    def test_withdrawn_candidate_leaves_recall_and_ranking(self):
        prefix = 'gone'
        rows = [agreement(f'{prefix}-{index:02d}') for index in range(1, 7)]
        self.install_rows(rows, batch='gone-feed')
        first = self.page(f'{prefix}-p1', limit=2)
        self.assertEqual(self.keys(first), ['gone-01', 'gone-02'])
        self.install_rows([withdraw('gone-05', 2)], batch='gone-withdraw',
                          expected=1, at=self.at + 10)
        second = self.next_page(prefix, 2, limit=2)
        third = self.next_page(prefix, 3, limit=2)
        self.assertEqual(self.keys(second), ['gone-03', 'gone-04'])
        self.assertEqual(self.keys(third), ['gone-06'])
        flat = self.keys(first) + self.keys(second) + self.keys(third)
        self.assertNotIn('gone-05', flat)
        self.assertCountEqual(flat, [f'gone-{index:02d}' for index in (1, 2, 3, 4, 6)])
        # 召回层同样不再为撤回候选建索引、打分或排位。
        with self.desk.store.transaction() as tx:
            catalog = head(tx)
            live = snapshot(tx, catalog, self.at)
        frame = RequestFrame.read(
            {**self.case['normal'], 'request': 'gone-probe', 'limit': 2}, self.reader)
        ledger = ThreadLedger('gone-p1', 1, ('gone-01', 'gone-02'))
        eligible_rows = round_rows(catalog, frame, live, ledger, RequestDialogue.read(frame.facts))
        terms = prepare(frame, catalog)
        hits = finder.retrieve_rows(terms, catalog, frame, live, eligible_rows, budget=16).hits
        self.assertNotIn('gone-05', {hit.row['key'] for hit in hits})

    def test_internal_archive_conversion_invalidates_old_candidate(self):
        prefix = 'arc'
        rows = [agreement(f'{prefix}-{index:02d}') for index in range(1, 7)]
        self.install_rows(rows, batch='arc-feed')
        first = self.page(f'{prefix}-p1', limit=2)
        self.assertEqual(self.keys(first), ['arc-01', 'arc-02'])
        self.install_rows([internal_archive('arc-05')], batch='arc-internal',
                          expected=1, at=self.at + 10)
        second = self.next_page(prefix, 2, limit=2)
        third = self.next_page(prefix, 3, limit=2)
        flat = self.keys(first) + self.keys(second) + self.keys(third)
        self.assertNotIn('arc-05', flat)
        self.assertCountEqual(flat, [f'arc-{index:02d}' for index in (1, 2, 3, 4, 6)])
        with self.desk.store.transaction() as tx:
            catalog = head(tx)
            live = snapshot(tx, catalog, self.at + 20)
        frame = RequestFrame.read(
            {**self.case['normal'], 'request': 'arc-probe', 'limit': 2, 'at': self.at + 20},
            self.reader)
        ledger = ThreadLedger('arc-p1', 1, ('arc-01', 'arc-02'))
        eligible_rows = round_rows(catalog, frame, live, ledger, RequestDialogue.read(frame.facts))
        self.assertNotIn('arc-05', [row['key'] for row in eligible_rows])

    def test_permission_narrowing_removes_uncited_candidate_immediately(self):
        prefix = 'guard'
        rows = [agreement(f'{prefix}-{index:02d}') for index in range(1, 6)]
        self.install_rows(rows, batch='guard-feed')
        first = self.page(f'{prefix}-p1', limit=2)
        self.assertEqual(self.keys(first), ['guard-01', 'guard-02'])
        self.desk.update({'event': 'guard-narrow', 'kind': 'access', 'target': 'guard-04',
                          'revision': 1, 'at': self.at + 5, 'data': {'roles': ['reviewer']}})
        second = self.next_page(prefix, 2, limit=2, at=self.at + 10)
        self.assertEqual(self.keys(second), ['guard-03', 'guard-05'])
        flat = self.keys(first) + self.keys(second)
        self.assertNotIn('guard-04', flat)
        self.assertCountEqual(flat, [f'guard-{index:02d}' for index in (1, 2, 3, 5)])

    def test_cursor_token_resumes_round_without_follows(self):
        prefix = 'cur'
        rows = [agreement(f'{prefix}-{index:02d}') for index in range(1, 6)]
        self.install_rows(rows, batch='cur-feed')
        first = self.page(f'{prefix}-p1', limit=2)
        token = first['pagination']['next_cursor']
        self.assertTrue(token)
        second = self.page('cur-p2', cursor=token, query='问 合奏母带', limit=2)
        self.assertEqual(second['pagination']['thread'], 'cur-p1')
        self.assertEqual(second['pagination']['page'], 2)
        self.assertEqual(self.keys(second), ['cur-03', 'cur-04'])
        third = self.page('cur-p3', cursor=second['pagination']['next_cursor'],
                          query='问 合奏母带', limit=2)
        self.assertEqual(self.keys(third), ['cur-05'])
        self.assertFalse(third['pagination']['has_more'])
        flat = self.keys(first) + self.keys(second) + self.keys(third)
        self.assertEqual(len(flat), len(set(flat)))
        self.assertCountEqual(flat, {f'cur-{index:02d}' for index in range(1, 6)})
        with self.assertRaisesRegex(Problem, 'INVALID_CURSOR'):
            self.page('cur-bad', cursor='not-a-valid-cursor', query='问 合奏母带')

    def test_round_ledger_survives_process_restart(self):
        prefix = 'restart'
        rows = [agreement(f'{prefix}-{index:02d}') for index in range(1, 5)]
        self.install_rows(rows, batch='restart-feed')
        first = self.page(f'{prefix}-p1', limit=2)
        self.assertEqual(self.keys(first), ['restart-01', 'restart-02'])
        restarted = type(self.desk)(self.path)
        second = restarted.lookup(
            {'at': self.at, 'request': 'restart-p2', 'query': '还有呢',
             'follows': 'restart-p1', 'facts': dict(self.case['normal']['facts']), 'limit': 2},
            self.reader)
        self.assertEqual(self.keys(second), ['restart-03', 'restart-04'])
        self.assertEqual(second['pagination']['cited_count'], 4)

    def test_full_round_combines_new_publication_and_all_invalidation_kinds(self):
        prefix = 'hall'
        rows = [agreement(f'{prefix}-{index:02d}') for index in range(1, 7)]
        self.install_rows(rows, batch='hall-feed')
        first = self.page(f'{prefix}-p1', limit=2)
        self.assertEqual(self.keys(first), ['hall-01', 'hall-02'])
        # 中途：新公开合规终版 hall-07；撤回 hall-04；转内部留档 hall-05；收权 hall-06。
        self.install_rows([
            agreement('hall-07'),
            withdraw('hall-04', 2),
            internal_archive('hall-05'),
        ], batch='hall-mid', expected=1, at=self.at + 15)
        self.desk.update({'event': 'hall-narrow', 'kind': 'access', 'target': 'hall-06',
                          'revision': 1, 'at': self.at + 20, 'data': {'roles': ['reviewer']}})
        second = self.next_page(prefix, 2, limit=2, at=self.at + 30)
        self.assertEqual(self.keys(second), ['hall-03', 'hall-07'])
        self.assertFalse(second['pagination']['has_more'])
        delivered = self.keys(first) + self.keys(second)
        self.assertEqual(len(delivered), len(set(delivered)))
        self.assertCountEqual(delivered, ['hall-01', 'hall-02', 'hall-03', 'hall-07'])
        for gone in ('hall-04', 'hall-05', 'hall-06'):
            self.assertNotIn(gone, delivered)

    def test_release_audience_narrowing_excludes_uncited_candidate(self):
        prefix = 'authz'
        rows = [agreement(f'{prefix}-{index:02d}') for index in range(1, 6)]
        self.install_rows(rows, batch='authz-feed')
        first = self.page(f'{prefix}-p1', limit=2)
        self.assertEqual(self.keys(first), ['authz-01', 'authz-02'])
        narrowed = agreement('authz-04', revision=2, audience=('reviewer',))
        self.install_rows([narrowed], batch='authz-narrow', expected=1, at=self.at + 10)
        second = self.next_page(prefix, 2, limit=2)
        self.assertEqual(self.keys(second), ['authz-03', 'authz-05'])
        self.assertNotIn('authz-04', self.keys(second))

    def test_page_token_alias_resumes_round(self):
        rows = [agreement(f'alias-{index:02d}') for index in range(1, 4)]
        self.install_rows(rows, batch='alias-feed')
        first = self.page('alias-p1', limit=2)
        self.assertEqual(self.keys(first), ['alias-01', 'alias-02'])
        token = first['page_token']
        self.assertEqual(token, first['pagination']['page_token'])
        second = self.desk.lookup(
            {'at': self.at, 'request': 'alias-p2', 'query': '问 合奏母带',
             'facts': dict(self.case['normal']['facts']), 'limit': 2, 'page_token': token},
            self.reader)
        self.assertEqual(self.keys(second), ['alias-03'])
        self.assertFalse(second['has_more'])

    def test_http_dispatch_paginates_with_cursor(self):
        from ensemblecopy.domain import ROUTE
        from ensemblecopy.http_api import dispatch
        rows = [agreement(f'http-{index:02d}') for index in range(1, 5)]
        self.install_rows(rows, batch='http-feed')
        status, first = dispatch(self.desk, 'POST', ROUTE,
                                 {'at': self.at, 'request': 'http-p1',
                                  'query': '问 合奏母带', 'facts': dict(self.case['normal']['facts']),
                                  'limit': 2})
        self.assertEqual(status, 200)
        self.assertEqual(self.keys(first), ['http-01', 'http-02'])
        status, second = dispatch(self.desk, 'POST', ROUTE,
                                  {'at': self.at, 'request': 'http-p2',
                                   'query': '问 合奏母带', 'facts': dict(self.case['normal']['facts']),
                                   'limit': 2, 'cursor': first['pagination']['next_cursor']})
        self.assertEqual(status, 200)
        self.assertEqual(self.keys(second), ['http-03', 'http-04'])
        self.assertFalse(second['pagination']['has_more'])
