"""Optional local evidence, never silently treating missing data as a negative."""
import argparse
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def empty_map():
    return dict(diseases=[], ambiguities={}, documents=[], rows=[])


def load_therapy_index(default, supplied=None):
    if supplied is not None:
        return supplied, dict(status='provided_by_caller')
    path = Path(os.environ.get('PHARMARADAR_THERAPY_INDEX') or default)
    receipt = dict(path=path.name, checked_at=utcnow())
    try:
        raw = path.read_bytes()
        data = json.loads(raw)
        if not isinstance(data, dict) or any(not isinstance(data.get(k), type(v))
                                            for k,v in empty_map().items()):
            raise ValueError('Invalid therapy map structure')
        return data, dict(receipt, status='loaded', sha256=hashlib.sha256(raw).hexdigest())
    except FileNotFoundError:
        return empty_map(), dict(receipt, status='missing')
    except (OSError, ValueError, TypeError):
        return empty_map(), dict(receipt, status='invalid_or_unreadable')


def access_index_path(default):
    return Path(os.environ.get('PHARMARADAR_RU_ACCESS_INDEX') or default)


def rebuild_access(raw, observed_on, minimum_counts, *, parser, source_url):
    """Rebuild from operator-authorized official HTML. Bounds must be reviewed independently."""
    observed = date.fromisoformat(observed_on)
    if observed > datetime.now(timezone.utc).date():
        raise ValueError('Future observation')
    if set(minimum_counts) != {'1', '2'} or any(type(n) is not int or n < 1 for n in minimum_counts.values()):
        raise ValueError('Independent positive count bounds required for both tables')
    rows = parser(raw, minimum_counts)
    counts = {}
    for group in (1, 2):
        part = [r for r in rows if r['list'] == group]
        counts[str(group)] = len(part)
        if len(part) < minimum_counts[str(group)] or [r['row'] for r in part] != list(range(1,len(part)+1)):
            raise ValueError('Truncated or non-contiguous rows')
        for r in part:
            if not r['name'] or not r['decision_dates'] or any(date.fromisoformat(d)>observed for d in r['decision_dates']):
                raise ValueError('Invalid row evidence')
    if len(rows) != sum(counts.values()):
        raise ValueError('Unexpected group')
    return dict(source_url=source_url, observed_on=observed_on, counts=counts,
                provenance='operator_supplied_official_html_unverified_origin',
                raw_sha256=hashlib.sha256(raw).hexdigest(),
                scope='Numbered purchase lists 1 and 2 only; independent minimum counts supplied by operator',
                general_age_rule=None, rows=rows)


def write_new_json(path, data):
    """Exclusive output: do not overwrite an existing reviewed snapshot."""
    path=Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload=json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n'
    with path.open('x',encoding='utf-8') as f:
        f.write(payload)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--html',required=True,type=Path)
    p.add_argument('--observed-on',required=True)
    p.add_argument('--min-list-1',required=True,type=int)
    p.add_argument('--min-list-2',required=True,type=int)
    p.add_argument('--out',required=True,type=Path)
    a=p.parse_args()
    from radar.ru_access import parse_tables, URL
    raw=a.html.read_bytes()
    if len(raw)>8_000_000: raise ValueError('HTML too large')
    data=rebuild_access(raw,a.observed_on,{'1':a.min_list_1,'2':a.min_list_2},parser=parse_tables,source_url=URL)
    write_new_json(a.out,data)

if __name__=='__main__':
    main()
