"""Bounded public catalogue discovery; metadata never promoted to recommendations."""
from datetime import datetime, timezone
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import json
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

HOSTS={'JP':{'minds.jcqhc.or.jp'},'CN':{'www.nhc.gov.cn','cs.medjournals.cn','cmab.yiigle.com'},'translation':{'www.wikidata.org'}}


def allowed(url,hosts):
    p=urlsplit(url)
    return p.scheme=='https' and p.hostname in hosts and not p.username and not p.password and p.port in (None,443)



RESTRICTED_HOSTS={'minds.jcqhc.or.jp','medjournals.cn','yiigle.com'}

def rights_restricted(url):
    host=urlsplit(url).hostname or ''
    return any(host==h or host.endswith('.'+h) for h in RESTRICTED_HOSTS)


def fetch(url,hosts):
    class Redirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not allowed(newurl,hosts): raise ValueError('Redirect outside catalogue')
            return super().redirect_request(req,fp,code,msg,headers,newurl)
    if not allowed(url,hosts): raise ValueError('Outside catalogue')
    with build_opener(Redirect()).open(Request(url,headers={'User-Agent':'PharmaRadar source discovery/1.0'}),timeout=12) as r:
        raw=r.read(4_000_001)
        if len(raw)>4_000_000: raise ValueError('Response too large')
        return raw,r.headers.get_content_type(),r.geturl()


class Links(HTMLParser):
    def __init__(self): super().__init__(); self.href=None; self.parts=[]; self.links=[]; self.text=[]
    def handle_starttag(self,tag,attrs):
        if tag=='a': self.href=dict(attrs).get('href'); self.parts=[]
    def handle_data(self,data):
        self.text.append(data)
        if self.href: self.parts.append(data)
    def handle_endtag(self,tag):
        if tag=='a' and self.href:
            self.links.append((' '.join(self.parts).strip(),self.href)); self.href=None


NO_RESULT_MARKERS = (
    "no results", "0 results", "no matching results",
    "検索結果がありません", "検索結果はありません", "該当する情報はありません", "該当する結果はありません",
    "未找到", "没有找到", "暂无结果", "无相关结果", "没有相关结果", "未检索到",
)


def _explicit_no_results(text):
    normalized = " ".join(str(text or "").casefold().split())
    return any(marker.casefold() in normalized for marker in NO_RESULT_MARKERS)


def now(): return datetime.now(timezone.utc).isoformat()


def discover_asia(selected,country,*,loader=fetch,catalogue_permissions=()):
    hosts=HOSTS[country]
    lang='ja' if country=='JP' else 'zh'
    term=selected.get('family_name_en') or selected.get('name_en')
    local=selected.get('family_name_'+lang) or selected.get('name_'+lang)
    receipts=[]; docs=[]; seen=set()
    permissions=set(catalogue_permissions)
    if country=='JP' and 'minds.jcqhc.or.jp' not in permissions:
        r=dict(source='Minds public search',query_url='https://minds.jcqhc.or.jp/search/',status='source_unavailable',reason='rights_permission_required',checked_at=now())
        return dict(country=country,status='source_unavailable',coverage='none',documents=[],recommendations=[],guideline_evidence=[],guideline_candidates=[],therapy_evidence=[],edition_history=[],source_receipts=[r],discovery=dict(status='source_unavailable',sources=[r]),gap_reason='Minds rights permission required; use authorized local documents.')
    def request(name,url,allowed_hosts):
        receipt=dict(source=name,query_url=url,checked_at=now())
        receipts.append(receipt)
        if rights_restricted(url) and urlsplit(url).hostname not in permissions:
            receipt.update(status='source_unavailable',reason='rights_permission_required')
            return None
        try:
            effective_hosts={h for h in allowed_hosts if not rights_restricted('https://'+h) or h in permissions}
            response=loader(url,effective_hosts)
            raw,ctype,final=response[:3]
            metadata=response[3] if len(response)>3 else {}
            if not allowed(final,effective_hosts): raise ValueError('Unexpected final URL')
            receipt.update(status='needs_manual_review',sha256=sha256(raw).hexdigest(),final_url=final,content_type=ctype)
            receipt.update({k:metadata[k] for k in ('retrieved_at','response_origin','redirect_verified') if k in metadata})
            return raw,ctype,final,receipt
        except (OSError,ValueError,TypeError) as e:
            receipt.update(status='source_unavailable',reason=type(e).__name__)
            return None
    # Multilingual search is only a query expansion; identity remains ICD-selected.
    if term and not local:
        u='https://www.wikidata.org/w/api.php?'+urlencode(dict(action='wbsearchentities',search=term,language='en',uselang=lang,format='json',limit=5))
        got=request('Wikidata translation candidates',u,HOSTS['translation'])
        if got:
            raw,_,_,r=got
            try:
                hits=json.loads(raw)['search']
                labels={x['label'] for x in hits if isinstance(x.get('label'),str) and x.get('match',{}).get('language')=='en' and x.get('match',{}).get('text','').casefold()==term.casefold() and x.get('label')!=term}
                if len(labels)==1: local=next(iter(labels)); r.update(status='found',query_expansion=local)
                else: r.update(status='needs_manual_review',reason='No unique translated search label')
            except (ValueError,KeyError,TypeError): r.update(reason='Unrecognized translation response')
    for query in dict.fromkeys(x for x in (local,term) if x):
        if country=='JP':
            urls=[('Minds public search','https://minds.jcqhc.or.jp/wp-json/wp/v2/search?'+urlencode(dict(search=query,per_page=30))),('Minds search UI','https://minds.jcqhc.or.jp/search/?'+urlencode(dict(keyword=query)))]
        else:
            urls=[('NHC public CMS','https://www.nhc.gov.cn/cms-search/search.do?'+urlencode(dict(searchWord=query,page=1,rows=30))),('CMA MedNexus','https://cs.medjournals.cn/search?'+urlencode(dict(keyword=query)))]
        for name,url in urls:
            got=request(name,url,hosts)
            if not got: continue
            raw,ctype,final,r=got
            try:
                if 'json' in ctype:
                    data=json.loads(raw)
                    if not isinstance(data,list): raise ValueError('Unrecognized search response')
                    links=[(str(x.get('title','')),str(x.get('url',''))) for x in data if isinstance(x,dict)]
                elif 'html' in ctype:
                    p=Links(); p.feed(raw.decode('utf-8',errors='replace')); links=p.links
                    if not links and not _explicit_no_results(" ".join(p.text)):
                        r.update(status='needs_manual_review',
                                 reason='Search page exposed neither result links nor an explicit no-results marker',
                                 checked_links=0)
                        continue
                else: raise ValueError('Unsupported catalogue response')
            except (ValueError,TypeError):
                r.update(status='needs_manual_review',reason='Catalogue response not parsed')
                continue
            found=0
            for title,href in links[:1000]:
                title=unescape(title); dest=urljoin(final,href)
                if not title or query.casefold() not in title.casefold() or not allowed(dest,hosts) or (rights_restricted(dest) and urlsplit(dest).hostname not in permissions) or dest==final: continue
                if not any(w in title.casefold() for w in ('ガイドライン','指南','共识','guideline','consensus')): continue
                found+=1
                if dest in seen or len(docs)>=30: continue
                seen.add(dest)
                docs.append(dict(id=country+':'+sha256(dest.encode()).hexdigest()[:20],country=country,title=title,url=dest,
                                 status='needs_manual_review',edition=None,publication_date=None,organization=None,
                                 access='catalogue_metadata',full_text_status='not_checked',catalogue_source=name,
                                 retrieved_at=r.get('retrieved_at',r['checked_at']),coverage='partial'))
            r.update(status='found' if found else 'not_found_in_checked_search',
                     matched=found,checked_links=min(len(links),1000))
    cat=[r for r in receipts if r['source']!='Wikidata translation candidates']
    states={r.get('status') for r in cat}
    completed=bool(states & {'found','not_found_in_checked_search'})
    unavailable='source_unavailable' in states
    manual='needs_manual_review' in states
    if docs or manual:
        status='needs_manual_review'
    elif completed and unavailable:
        status='partial'
    elif completed:
        status='not_found_in_checked_search'
    elif unavailable:
        status='source_unavailable'
    else:
        status='needs_manual_review'
    return dict(country=country,status=status,coverage='partial' if docs else 'none',documents=docs,recommendations=[],
                guideline_evidence=[],guideline_candidates=[],therapy_evidence=[],edition_history=[],source_receipts=receipts,
                discovery=dict(status=status,sources=receipts),gap_reason='Catalogue metadata only; issuer, edition, cohort and recommendation text require verification.')
