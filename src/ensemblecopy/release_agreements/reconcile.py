from collections import defaultdict
from ..primitives import Problem


def apply_changes(previous, incoming):
    keyed = {entry['key']:entry for entry in incoming}
    removed = dict(previous.tombstones)
    visible = dict(previous.rows)
    policy = dict(previous.scoped)
    changed, noops = [], []
    for ref,current in keyed.items():
        source = visible.get(ref)
        revision = current['revision']
        last_removed = removed.get(ref,0)
        last_served = source['revision'] if source else 0
        if revision < max(last_removed,last_served):
            raise Problem('STALE_SOURCE_REVISION',ref,409)
        if revision == max(last_removed,last_served):
            if current != source and not (current['withdraw'] and revision == last_removed):
                raise Problem('EDITION_RECORD_CONFLICT',ref,409)
            noops.append(ref)
            continue
        changed.append(ref)
        if current['withdraw']:
            removed[ref] = revision
            visible.pop(ref,None)
            policy.pop(ref,None)
            continue
        visible[ref] = current
        policy[ref] = current['audience']
    return visible, removed, policy, sorted(changed), sorted(noops)


def recover_rows(active, archive):
    view = {}
    for ref, entry in archive.rows.items():
        if active.tombstones.get(ref,0) < entry['revision']:
            old = set(entry['audience'])
            now = set(active.scoped.get(ref,entry['audience']))
            shared = old & now
            if 'all' in old|now:
                shared = now if 'all' in old else old
            view[ref] = dict(entry,audience=sorted(shared))
    return view, active.tombstones.copy(), active.scoped.copy()


def playable_rights(contracts):
    coverage = defaultdict(dict)
    invalid, held = [], []
    for release_ref, agreement in sorted(contracts.items()):
        terms = agreement['fields']
        starts = max(agreement['opens'], terms['release_at'])
        if terms['copy_mode'] == 'internal':
            held.append(release_ref)
            continue
        if starts >= agreement['closes']:
            invalid.append(release_ref)
            continue
        for member in terms['roster']:
            scope = (terms['edition_tag'], terms['take'], member)
            coverage[scope].setdefault(terms['custodian'], []).append((release_ref, starts, agreement['closes']))
    return coverage, held, invalid


def summarize_change(before, after):
    released, internal, invalid = playable_rights(after)
    prior, _, _ = playable_rights(before)
    rendered = []
    for (edition, mix, member), plans in sorted(released.items()):
        contacts = [{'custodian': contact, 'agreements': [item[0] for item in records],
                     'earliest_copy': min(item[1] for item in records)} for contact,records in sorted(plans.items())]
        rendered.append({'release': edition, 'take': mix, 'role': member, 'copy_contacts': contacts})
    lost = [dict(release=edition, take=mix, role=member) for edition, mix, member in sorted(prior.keys()-released.keys())]
    return {'signed_release_scope': rendered, 'removed_player_access': lost,
            'internal_recordings': internal, 'copy_window_missing': invalid}
