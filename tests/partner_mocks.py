"""An aiohttp-session stand-in that answers partner calls with httpx-style handlers."""

import inspect
from contextlib import asynccontextmanager

import httpx


class _Response:
    def __init__(self, response: httpx.Response):
        self.status = response.status_code
        self._content = response.content

    async def read(self) -> bytes:
        return self._content


class MockPartnerSession:
    def __init__(self, handler):
        self._handler = handler

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    @asynccontextmanager
    async def post(self, url, *, data, headers, **kwargs):
        response = self._handler(httpx.Request("POST", url, content=data, headers=headers))
        if inspect.isawaitable(response):
            response = await response
        yield _Response(response)
