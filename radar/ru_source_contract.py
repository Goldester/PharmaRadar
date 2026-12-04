"""Commercial adapter: two separate dated, bounded evidence channels."""
from radar.source_profile import utcnow, access_index_path


def collect(inn, *, aliases=(), workbook=None, snapshot_date=None, sheet='Действующий', access_index=None, live=False):
    from radar import ru_registration as grls, ru_access as access
    def guarded(call, schema, url, **kwargs):
        try:
            result=call(inn,aliases=aliases,**kwargs)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            result=dict(schema=schema,status='source_unavailable' if isinstance(exc,OSError) else 'needs_manual_review',
                        coverage='none',records=[],error=type(exc).__name__)
        result.setdefault('checked_at',utcnow())
        source=result.get('source') or {}
        source.setdefault('url',url)
        source.setdefault('snapshot_date',None)
        source.setdefault('observed_on',None)
        result['source']=source
        return result
    grls_kwargs=dict(snapshot_date=snapshot_date,sheet=sheet)
    if workbook is not None: grls_kwargs['workbook']=workbook
    reg=guarded(grls.search,grls.SCHEMA,grls.PORTAL,**grls_kwargs)
    acc=guarded(access.search,access.SCHEMA,access.URL,index=access_index if access_index is not None else access_index_path(access.INDEX),live=live)
    return dict(schema='pharmaradar.ru_source_bundle.v1',query=dict(inn=inn,aliases=list(aliases)),territory='RU',checked_at=utcnow(),
                registration=reg,access_programs=[acc],funded_patients=None,funded_share=None,finance_ready=False)
