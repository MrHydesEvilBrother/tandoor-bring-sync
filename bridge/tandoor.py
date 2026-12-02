from urllib.parse import urljoin, urlsplit

import aiohttp

from .config import BridgeError
from .http import IDENTITY_ENCODING, MAX_IDENTITY_BODY, json_body


ENTRY_LIMIT = 1000


def same_endpoint(target, expected):
    try:
        default = 443 if expected.scheme == 'https' else 80
        target_port = target.port if target.port is not None else default
        expected_port = expected.port if expected.port is not None else default
        return (target.username is None and target.password is None and
                (target.scheme, target.hostname, target_port, target.path) ==
                (expected.scheme, expected.hostname, expected_port, expected.path))
    except ValueError:
        return False


class TandoorAccessError(BridgeError):
    """The server explicitly rejected connection-level access."""


class TandoorClient:
    def __init__(self, session, config):
        self.session = session
        self.config = config
        self.endpoint = config.tandoor_url + "/api/shopping-list-entry/"

    def safe_url(self, value, current=None):
        url = urljoin(current or self.endpoint, value)
        target, expected = urlsplit(url), urlsplit(self.endpoint)
        if not same_endpoint(target, expected):
            raise BridgeError("Tandoor returned an unexpected pagination link. Token will not be forwarded.")
        if target.fragment:
            raise BridgeError("Invalid pagination link.")
        return url

    async def current_user_id(self):
        """The preferences endpoint is scoped to the token user by Tandoor."""
        url = self.config.tandoor_url + "/api/user-preference/"
        try:
            async with self.session.get(url, headers={
                "Authorization": f"{self.config.tandoor_auth_scheme} {self.config.tandoor_token}",
                "Accept": "application/json", **IDENTITY_ENCODING}, allow_redirects=False, auto_decompress=False) as response:
                if response.status != 200:
                    error = TandoorAccessError if response.status in (401, 403) else BridgeError
                    raise error(f"Tandoor user verification HTTP {response.status}.")
                data = await json_body(response, MAX_IDENTITY_BODY)
        except (aiohttp.ClientError, TimeoutError, ValueError):
            raise BridgeError("Tandoor user verification is unavailable.") from None
        rows = data.get("results") if isinstance(data, dict) else data
        if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)
                or not isinstance(rows[0].get("user"), dict)
                or type(rows[0]["user"].get("id")) is not int):
            raise BridgeError("Tandoor did not return an unambiguous user ID for this token.")
        return rows[0]["user"]["id"]

    async def entries(self):
        url = self.endpoint + "?page_size=200"
        seen_urls, records, ids = set(), [], set()
        expected_count = None
        while url:
            if url in seen_urls or len(seen_urls) >= 100:
                raise BridgeError("Tandoor pagination is cyclic or too large; run aborted.")
            seen_urls.add(url)
            try:
                async with self.session.get(
                    url,
                    headers={"Authorization": f"{self.config.tandoor_auth_scheme} {self.config.tandoor_token}",
                             "Accept": "application/json", **IDENTITY_ENCODING},
                    allow_redirects=False, auto_decompress=False,
                ) as response:
                    if response.status != 200:
                        error = TandoorAccessError if response.status in (401, 403) else BridgeError
                        raise error(f"Tandoor HTTP {response.status}; check URL, token and permissions.")
                    payload = await json_body(response, require_json=False)
            except (aiohttp.ClientError, TimeoutError, ValueError):
                raise BridgeError("Tandoor is unavailable or response is not valid JSON.") from None
            if isinstance(payload, list):
                if len(seen_urls) != 1:
                    raise BridgeError("Tandoor pagination changed format.")
                page, following = payload, None
            elif isinstance(payload, dict) and isinstance(payload.get("results"), list):
                page, following = payload["results"], payload.get("next")
                count = payload.get("count")
                if type(count) is not int or count < 0 or (following is not None and not isinstance(following, str)):
                    raise BridgeError("Invalid Tandoor pagination.")
                if expected_count is not None and count != expected_count:
                    raise BridgeError("Tandoor list changed during retrieval; retry on the next run.")
                if count >= ENTRY_LIMIT:
                    raise BridgeError("Tandoor returned at least 1000 entries; API limit may have been reached. Clean up the list first.")
                expected_count = count
            else:
                raise BridgeError("Unknown Tandoor response format; no transfer.")
            # Tandoor can silently cap the collection at this boundary.
            if len(records) + len(page) >= ENTRY_LIMIT:
                raise BridgeError("Tandoor returned at least 1000 entries; API limit may have been reached. Clean up the list first.")
            for row in page:
                if not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] < 1:
                    raise BridgeError("Tandoor entry has no valid ID.")
                if row["id"] in ids:
                    raise BridgeError("Duplicate Tandoor ID during pagination; retry on the next run.")
                ids.add(row["id"])
                records.append(row)
            url = self.safe_url(following, url) if following else None
        if expected_count is not None and expected_count != len(records):
            raise BridgeError("Incomplete Tandoor response; no transfer.")
        return records
