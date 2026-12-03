from collections import defaultdict

from .contracts import Listing
from ..primitives import Problem, fingerprint, integer, key, real, text, vector, words


from dataclasses import dataclass

@dataclass(frozen=True)
class SessionPapersAttributes:
    roster: tuple[str, ...]
    edition_tag: str
    custodian: str
    copy_mode: str
    release_at: int
    take: str

    @classmethod
    def read(cls, attributes):
        unknown = sorted(set(attributes) - {'roster', 'edition_tag', 'custodian', 'copy_mode', 'release_at', 'take'})
        if unknown:
            raise Problem('UNRECOGNIZED_ATTRIBUTE', unknown[0])
        if 'roster' not in attributes:
            raise Problem('ATTRIBUTE_MISSING', 'roster')
        roster = words(attributes['roster'], 'roster')
        if 'edition_tag' not in attributes:
            raise Problem('ATTRIBUTE_MISSING', 'edition_tag')
        edition_tag = text(attributes['edition_tag'], 'edition_tag', 96)
        if 'custodian' not in attributes:
            raise Problem('ATTRIBUTE_MISSING', 'custodian')
        custodian = text(attributes['custodian'], 'custodian', 96)
        if 'copy_mode' not in attributes:
            raise Problem('ATTRIBUTE_MISSING', 'copy_mode')
        copy_mode = text(attributes['copy_mode'], 'copy_mode', 96)
        if copy_mode not in ('reference', 'distribution', 'internal'):
            raise Problem('ATTRIBUTE_OUT_OF_DOMAIN', 'copy_mode')
        if 'release_at' not in attributes:
            raise Problem('ATTRIBUTE_MISSING', 'release_at')
        release_at = integer(attributes['release_at'], 'release_at')
        if 'take' not in attributes:
            raise Problem('ATTRIBUTE_MISSING', 'take')
        take = text(attributes['take'], 'take', 96)
        if take not in ('raw', 'final', 'rehearsal'):
            raise Problem('ATTRIBUTE_OUT_OF_DOMAIN', 'take')
        return cls(
            roster=roster,
            edition_tag=edition_tag,
            custodian=custodian,
            copy_mode=copy_mode,
            release_at=release_at,
            take=take,
        )

    def export(self):
        return {
            'roster': self.roster,
            'edition_tag': self.edition_tag,
            'custodian': self.custodian,
            'copy_mode': self.copy_mode,
            'release_at': self.release_at,
            'take': self.take,
        }


def recording_return_scope(fields):
    if not fields['roster'] or fields['copy_mode'] == 'reference' and fields['take'] == 'raw':
        raise Problem('RECORDING_SCOPE_NOT_SIGNED')


def validate_fields(fields, schema):
    verified = SessionPapersAttributes.read(fields).export()
    recording_return_scope(verified)
    return verified


def review_rows(stream, policy, market):
    versions = defaultdict(list)
    rejected = []
    for line, raw in enumerate(stream, 1):
        try:
            listing = Listing.read(raw, market)
            row = listing.envelope()
            if not listing.withdraw:
                row['fields'] = validate_fields(listing.fields, policy)
        except Problem as error:
            rejected.append({'line': line, **error.response()})
            continue
        versions[listing.key].append((line, row))
    ordered = []
    for identity, candidates in sorted(versions.items()):
        values = defaultdict(list)
        newest = max(row['revision'] for _, row in candidates)
        for line, row in candidates:
            if row['revision'] == newest:
                values[fingerprint(row)].append((line,row))
            else:
                rejected.append({'line': line, 'error': 'SUPERSEDED_FEED_ROW', 'key': identity})
        if len(values) != 1:
            for colliding in values.values():
                rejected.extend({'line': line, 'error': 'REVISION_CONTENT_COLLISION', 'key': identity} for line, _ in colliding)
            continue
        copies = next(iter(values.values()))
        ordered.append(copies[0][1])
        rejected.extend({'line': line, 'error': 'DUPLICATE_FEED_ROW', 'key': identity} for line, _ in copies[1:])
    return ordered, sorted(rejected, key=lambda issue: issue['line'])
