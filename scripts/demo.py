"""Show idempotent HTTP creation, a real 302 and gRPC resolution."""

import asyncio
import json
import os
from uuid import uuid4

import grpc
import httpx

from shortener.client import RestClient
from shortener.generated import shortener_pb2 as pb
from shortener.generated import shortener_pb2_grpc as rpc


async def main():
    key = str(uuid4())
    api_key = os.getenv("API_KEY", "local-demo-key")
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000") as http:
        client = RestClient(http, api_key)
        first = await client.create("https://example.com/my-article", key)
        repeated = await client.create("https://example.com/my-article", key)
        assert first["code"] == repeated["code"]
        print("Creation and replay returned the same link:", json.dumps(first, indent=2))
        redirect = await http.get(f"/{first['code']}", follow_redirects=False)
        assert redirect.status_code == 302
        print("Browser response:", redirect.status_code, redirect.headers["location"])
        async with grpc.aio.insecure_channel("127.0.0.1:50051") as channel:
            resolved = await rpc.ShortenerStub(channel).ResolveLink(
                pb.ResolveLinkRequest(code=first["code"]), timeout=1
            )
            print("gRPC resolved the same URL:", resolved.url)
        await asyncio.sleep(1.2)
        stats = await http.get(
            f"/api/v1/links/{first['code']}/stats",
            headers={"Authorization": f"Bearer {api_key}"},
        )
        stats.raise_for_status()
        print("Saved statistics:", json.dumps(stats.json(), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
