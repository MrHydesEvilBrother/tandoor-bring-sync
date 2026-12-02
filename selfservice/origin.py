"""Serialize the configured HTTPS origin as browsers send it in Origin."""
from ipaddress import IPv4Address, IPv6Address
import re
from urllib.parse import urlsplit


def browser_https_origin(value):
    try:
        if not re.fullmatch(r'(?i:https)://(?:\[[0-9a-fA-F:.]+\]|[a-zA-Z0-9.-]+)(?::[0-9]+)?', value):
            raise ValueError()
        url = urlsplit(value)
        host = url.hostname
        port = url.port
        if port == 0:
            raise ValueError()
        if url.netloc.startswith('['):
            host = f'[{IPv6Address(host).compressed}]'
        else:
            labels = host.removesuffix('.').split('.')
            if any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in labels):
                raise ValueError()
            if re.fullmatch(r'[0-9]+|0x[0-9a-f]*', labels[-1]):
                # Reject alternative numeric IPv4 spellings. Browsers can
                # interpret these as a different host from an HTTP library.
                host = str(IPv4Address(host))
        return 'https://' + host + (f':{port}' if port not in (None, 443) else '')
    except (TypeError, ValueError):
        raise RuntimeError('TANDOOR_URL must be an unambiguous public HTTPS origin without a path or credentials') from None
