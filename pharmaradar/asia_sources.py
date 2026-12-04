"""Official catalogue metadata via the consent-aware RC3 response cache."""

from radar.asia_catalog_probe import allowed, discover_asia, fetch


def official_asia(country, selected, net, *, catalogue_permissions=()):
    def loader(url, hosts):
        if not allowed(url, hosts):
            raise ValueError("Outside catalogue allow-list")

        def get():
            raw, _content_type, final = fetch(url, hosts)
            return raw, final

        def check(raw, meta):
            if not allowed(meta.get("final", url), hosts):
                raise ValueError("Unexpected catalogue redirect")
            if not raw or len(raw) > 4_000_000:
                raise ValueError("Invalid catalogue response size")

        raw, meta = net.read(url, check, ttl=7 * 86400, limit=4_000_000, load=get)
        prefix = raw.lstrip(b"\xef\xbb\xbf \r\n\t")
        content_type = (
            "application/json" if prefix.startswith((b"{", b"[")) else
            "text/html" if prefix.startswith(b"<") else
            "application/octet-stream"
        )
        # Network's persisted receipt does not preserve final redirect identity.
        # Do not imply that historical redirect chains have been rechecked.
        return raw, content_type, url, dict(
            retrieved_at=meta.get("retrieved_at"),
            response_origin="consent_aware_response_cache",
            redirect_verified=False,
        )

    return discover_asia(selected, country, loader=loader, catalogue_permissions=catalogue_permissions)
