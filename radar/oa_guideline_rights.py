"""Conservative article-level JATS reuse check for automatic text extraction."""
import re
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

XLINK = '{http://www.w3.org/1999/xlink}href'
ALLOWED = re.compile(r'^/(?:licenses/by/(?:2\.0|2\.5|3\.0|4\.0)|publicdomain/zero/1\.0)/?$')


def approved_license(root):
    """Return a canonical CC BY/CC0 license URL; reject ambiguity and NC/ND."""
    nodes = root.findall('./front/article-meta/permissions/license')
    if not nodes:
        raise ValueError('article-level reuse license missing')
    accepted = set()
    for node in nodes:
        direct = node.get(XLINK) or node.get('href')
        links = [direct] if direct else [
            n.get(XLINK) or n.get('href') for n in node.iter()
            if n is not node and (n.get(XLINK) or n.get('href'))
        ]
        if not links:
            raise ValueError('article-level reuse license URL missing')
        for link in links:
            parsed = urlsplit(link)
            if (parsed.scheme not in ('http', 'https') or parsed.netloc.lower() != 'creativecommons.org'
                    or parsed.query or parsed.fragment or not ALLOWED.fullmatch(parsed.path)):
                raise ValueError('article-level reuse license not approved')
            accepted.add('https://creativecommons.org' + parsed.path.rstrip('/') + '/')
    if len(accepted) != 1:
        raise ValueError('conflicting article-level licenses')
    return accepted.pop()


def checked_article(raw, pmid):
    """Verify document identity and reuse permission before text is cached."""
    root = ET.fromstring(raw)
    if not any((n.text or '').strip() == str(pmid) for n in root.findall('./front/article-meta/article-id[@pub-id-type="pmid"]')):
        raise ValueError('article PMID mismatch')
    return root, approved_license(root)
