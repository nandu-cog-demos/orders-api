import asyncio

import httpx

from app.partners import PartnerClient


def test_partner_client_limits_concurrent_transport_requests():
    async def run():
        saturated = asyncio.Event()
        release = asyncio.Event()
        entered = 0

        async def handler(request):
            nonlocal entered
            entered += 1
            if entered == 16:
                saturated.set()
            await release.wait()
            return httpx.Response(200)

        async with httpx.AsyncClient(base_url="http://partners", transport=httpx.MockTransport(handler)) as http:
            client = PartnerClient(http)
            calls = [asyncio.create_task(client.post("/inventory/batch", json={})) for _ in range(32)]
            try:
                await asyncio.wait_for(saturated.wait(), timeout=2)
                assert entered == 16
            finally:
                release.set()
                responses = await asyncio.gather(*calls)

        assert entered == 32
        assert all(response.status_code == 200 for response in responses)

    asyncio.run(run())
