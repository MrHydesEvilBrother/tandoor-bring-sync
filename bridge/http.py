"""Read upstream data within explicit wire and decoded body limits."""
import json

from .config import BridgeError

MAX_BODY = 2 * 1024 * 1024
MAX_DETAIL_BODY = 256 * 1024
MAX_IDENTITY_BODY = 64 * 1024
MAX_LISTS = 2000
MAX_BRING_ITEMS = 5000
# Keep aiohttp from expanding a compressed response before the application can
# enforce its limit. Upstreams must honor the identity encoding request.
IDENTITY_ENCODING = {'Accept-Encoding': 'identity'}


class UpstreamBodyError(BridgeError):
    """The upstream did not return a bounded, usable response."""


async def read_body(response, limit=MAX_BODY):
    encodings = response.headers.getall('Content-Encoding', [])
    if any(value.strip().lower() != 'identity' for value in encodings):
        raise UpstreamBodyError('Unsupported upstream content encoding')
    if response.content_length is not None and response.content_length > limit:
        raise UpstreamBodyError('Upstream response exceeds the body limit')
    body = bytearray()
    async for chunk in response.content.iter_chunked(65536):
        if len(body) + len(chunk) > limit:
            raise UpstreamBodyError('Upstream response exceeds the body limit')
        body.extend(chunk)
    return body


async def json_body(response, limit=MAX_BODY, *, require_json=True):
    if require_json and not (response.content_type == 'application/json' or response.content_type.endswith('+json')):
        raise UpstreamBodyError('Upstream response is not JSON')
    try:
        return json.loads(await read_body(response, limit))
    except (ValueError, RecursionError):
        raise UpstreamBodyError('Upstream response is not valid JSON') from None
