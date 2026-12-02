from contextlib import asynccontextmanager
import json
from uuid import UUID

from bring_api import Bring
from bring_api.exceptions import BringAuthException, BringException
from bring_api.types import BringItemOperation

from .config import BridgeError
from .http import IDENTITY_ENCODING, MAX_BRING_ITEMS, MAX_LISTS, UpstreamBodyError, read_body


class BringAuthenticationError(BridgeError):
    """Credentials were rejected by Bring."""


class BringIdentityError(BridgeError):
    """Bring did not prove the expected authenticated account."""


def account_uuid(value):
    try:
        identifier = UUID(value)
        if identifier.int:
            return str(identifier)
    except (ValueError, AttributeError, TypeError):
        pass
    raise BringIdentityError("Bring did not prove the authenticated account.") from None


class BringListAccessError(BridgeError):
    """The configured list is no longer accessible to this account."""


class BringUnavailableError(BridgeError):
    """Bring could not complete a request."""


class _SingleDeliveryBring(Bring):
    """Pinned SDK transport policy, not an ownership authorization interface.

    bring-api 1.1.2 retries gateway errors even for PUT. Such an error may follow
    an applied mutation. Its retry=True flag disables that implicit redelivery.
    GETs may retry, but verification must not reuse an SDK ETag response cache.
    """
    async def _request(self, method, url, retry=False, **kwargs):
        self._etag.clear()
        self._site_cache.clear()
        kwargs['allow_redirects'] = False
        try:
            return await super()._request(method, url, retry=retry or method.upper() not in ('GET', 'HEAD'), **kwargs)
        finally:
            self._etag.clear()
            self._site_cache.clear()

    def reactivation_name(self, list_uuid, name):
        # Match the pinned SDK's catalog translation on both PUT and GET.
        locale = self._Bring__locale(list_uuid)
        wire = self._Bring__translate(name, from_locale=locale)
        return wire, self._Bring__translate(wire, to_locale=locale)


class _BringResponse:
    """The pinned SDK reads response text repeatedly, including for errors."""
    def __init__(self, response, body):
        self._response = response
        self._body = body
        self.status = response.status
        self.headers = response.headers

    def raise_for_status(self):
        self._response.raise_for_status()

    async def text(self):
        try:
            return self._body.decode(self._response.charset or 'utf-8')
        except (LookupError, UnicodeError):
            raise UpstreamBodyError('Invalid Bring response text') from None

    async def json(self):
        try:
            return json.loads(await self.text())
        except (ValueError, RecursionError):
            raise UpstreamBodyError('Invalid Bring response JSON') from None


class _BringSession:
    """Read each SDK response before closing it or passing it to the parser."""
    def __init__(self, session):
        self.session = session

    @asynccontextmanager
    async def _bounded(self, method, url, *, headers=None, **kwargs):
        async with self.session.request(method, url, headers={**(headers or {}), **IDENTITY_ENCODING},
                                        auto_decompress=False, **kwargs) as response:
            yield _BringResponse(response, await read_body(response))

    def post(self, url, **kwargs):
        return self._bounded('POST', url, **{**kwargs, 'allow_redirects': False})

    def get(self, url, **kwargs):
        return self._bounded('GET', url, **kwargs)

    async def request(self, method, url, **kwargs):
        async with self._bounded(method, url, **kwargs) as response:
            return response


class BringClient:
    def __init__(self, session, config):
        self.config = config
        if session is not None:
            # Pinned aiohttp 3.14.5 also transparently retries PUT/DELETE on a
            # disconnected keep-alive socket. Apply once for this shared session,
            # never toggle around an await (UI reads can share the session).
            session._retry_connection = False
        self.api = _SingleDeliveryBring(_BringSession(session), config.bring_email, config.bring_password)
        self.logged_in = False

    async def _call(self, method, *args):
        try:
            if not self.logged_in:
                await self.api.login()
                if (self.config.bring_account_uuid is not None and
                        account_uuid(self.api.uuid) != self.config.bring_account_uuid):
                    raise BringIdentityError("Bring returned a different authenticated account.")
                self.logged_in = True
            return await method(*args)
        except BringAuthException:
            self.logged_in = False
            raise BringAuthenticationError("Bring login failed. Check email/password; retry on the next run.") from None
        except (BringException, TimeoutError):
            raise BringUnavailableError("Bring request failed. Check service/connection; reconcile uncertain delivery before retrying.") from None

    async def lists(self):
        response = await self._call(self.api.load_lists)
        if len(response.lists) > MAX_LISTS:
            raise BringUnavailableError('Bring list count exceeds the safety limit')
        return [{"uuid": entry.listUuid, "name": entry.name} for entry in response.lists]

    async def validate_list(self):
        lists = await self.lists()
        if self.config.bring_list_name:
            matches = [entry for entry in lists if entry["name"] == self.config.bring_list_name]
            if len(matches) != 1:
                raise BridgeError("Bring list name is missing or ambiguous. Check the exact name or use a UUID.")
            if self.config.bring_list_uuid and self.config.bring_list_uuid != matches[0]["uuid"]:
                raise BridgeError("Bring list name and UUID do not match.")
            self.config.bring_list_uuid = matches[0]["uuid"]
        if self.config.bring_list_uuid not in {entry["uuid"] for entry in lists}:
            raise BringListAccessError("The configured Bring list is not accessible to this account.")

    def reactivation_name(self, name):
        try:
            return self.api.reactivation_name(self.config.bring_list_uuid, name)
        except (BringException, ValueError):
            raise BridgeError('Bring list translation is unavailable') from None

    async def snapshot(self):
        response = await self._call(self.api.get_list, self.config.bring_list_uuid)
        if response.uuid != self.config.bring_list_uuid:
            raise BridgeError("Bring returned a different list than requested.")
        # Both active and recently purchased items prove delivery of an uncertain PUT.
        check_item_count(response)
        entries = list(response.items.purchase) + list(response.items.recently)
        if any(not entry.uuid for entry in entries):
            raise BridgeError("Bring response contains items without a UUID.")
        return {entry.uuid for entry in entries}

    async def add(self, item):
        await self._call(self.api.batch_update_list, self.config.bring_list_uuid, item, BringItemOperation.ADD)


def check_item_count(response):
    if len(response.items.purchase) + len(response.items.recently) > MAX_BRING_ITEMS:
        raise BringUnavailableError('Bring item count exceeds the safety limit')
