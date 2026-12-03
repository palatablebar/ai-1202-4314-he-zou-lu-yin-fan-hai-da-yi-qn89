from .session_papers import service as intake
from .release_agreements import service as versions
from .request_dialogue import service as language
from .agreement_passages import service as finder
from .ensemble_scope import service as review
from .ensemble_scope.contracts import RequestDialogue
from .permission_events import service as signals
from .copy_advice import service as results
from . import pagination
from .domain import MARKET, FIELD_RULES
from .primitives import Principal, Problem, RequestFrame, integer, key, moment, record, vector
from .store import Store


class QuerySession:
    def __init__(self, connection, identity):
        self.reader = identity
        self.conn = connection
        self.release = versions.head(connection)
        self.owner = f'{identity.market}:{identity.role}:{identity.name}'

    def answer(self, raw):
        request = RequestFrame.read(record(raw,'query'),self.reader)
        origin = request.follows
        if origin and self.reader.name == 'anonymous':
            raise Problem('CONVERSATION_REQUIRES_IDENTITY',status=401)
        transcript = results.previous(self.conn,self.owner,origin)
        earlier, token = results.guard(self.conn,self.owner,request.request,raw)
        snapshot = signals.snapshot(self.conn,self.release,request.at)
        parsed = language.prepare(request,self.release,transcript)
        ledger = results.thread_ledger(self.conn,self.owner,request)
        if ledger is not None:
            # 整轮翻页：失效/已引候选在似然比召回与排位之前剔除，
            # 其余候选按当前目录、词典与授权重新检索。
            requirements = RequestDialogue.read(request.facts)
            round_rows = pagination.round_rows(
                self.release, request, snapshot, ledger, requirements)
            candidates = finder.retrieve_rows(
                parsed, self.release, request, snapshot, round_rows,
                budget=max(16, request.size*4, len(round_rows)))
        else:
            candidates = finder.retrieve(parsed,self.release,request,snapshot)
        output = review.decide(candidates,snapshot,request,parsed)
        return results.issue(self.conn,earlier,self.owner,token,request,parsed,candidates,output,ledger)


class Desk:
    def __init__(self, db):
        self.store = Store(db)

    def stage(self, payload):
        with self.store.transaction(write=True) as sql:
            accepted = intake.register(sql,payload,FIELD_RULES,MARKET)
        return accepted

    def release(self, payload):
        change = payload.get('aliases')
        origin = payload.get('batch')
        if origin is None and 'aliases' not in payload:
            raise Problem('RELEASE_HAS_NO_SOURCE')
        recorded = moment(payload.get('at'))
        with self.store.transaction(write=True) as sql:
            name = 'dictionary' if origin is None else key(origin,'batch')
            edits = () if origin is None else intake.get(sql,name)['rows']
            return versions.release(sql,payload.get('expected'),edits,change,name,recorded)

    def restore(self, payload):
        with self.store.transaction(write=True) as sql:
            expected, last = payload.get('expected'),payload.get('target')
            return versions.restore(sql,expected,last,moment(payload.get('at')))

    def update(self, payload):
        with self.store.transaction(write=True) as sql:
            return signals.write(sql,payload,versions.head(sql))

    def lookup(self, payload, actor):
        with self.store.transaction(write=True) as sql:
            return QuerySession(sql,actor).answer(payload)

    def lookup_many(self, arguments, actor):
        with self.store.transaction(write=True) as sql:
            session = QuerySession(sql,actor)
            queries = vector(arguments.get('queries'),'queries',24)
            return {'edition':session.release.number,'decisions':list(map(session.answer, queries))}

    def bootstrap(self, plan):
        with self.store.transaction(write=True) as con:
            latest = versions.head(con)
            if latest.number:
                raise Problem('BOOTSTRAP_REQUIRES_EMPTY_DESK',status=409)
            accepted = intake.register(con,plan['feed'],FIELD_RULES,MARKET)
            edition = versions.release(con,0,intake.get(con,accepted['batch'])['rows'],plan['aliases'],accepted['batch'],plan['at'])
            current = versions.head(con)
            applied = [signals.write(con,event,current) for event in plan['before']]
            return {'import':accepted,'release':edition,'signals':applied}

    def inspect(self):
        with self.store.transaction() as sql:
            catalog = versions.head(sql)
            return dict(edition=catalog.number,stamp=catalog.stamp,history=versions.history(sql,40),
                        current_records=len(catalog.rows),remembered_withdrawals=len(catalog.tombstones),
                        dictionary_entries=len(catalog.aliases),traffic=results.reconcile(sql))

    def health(self):
        return self.store.healthy()


def principal(role, identity=None):
    return Principal(identity or 'local-console',role,MARKET)
