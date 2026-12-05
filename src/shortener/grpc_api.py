import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime

import grpc

from shortener.domain import CreateCommand, Link, ServiceError
from shortener.generated import shortener_pb2 as pb
from shortener.generated import shortener_pb2_grpc as rpc
from shortener.service import ShortenerService

STATUS_CODES = {
    400: grpc.StatusCode.INVALID_ARGUMENT,
    401: grpc.StatusCode.UNAUTHENTICATED,
    403: grpc.StatusCode.PERMISSION_DENIED,
    404: grpc.StatusCode.NOT_FOUND,
    409: grpc.StatusCode.ALREADY_EXISTS,
    410: grpc.StatusCode.FAILED_PRECONDITION,
    503: grpc.StatusCode.UNAVAILABLE,
    504: grpc.StatusCode.DEADLINE_EXCEEDED,
}


def link_reply(link: Link, base_url: str) -> pb.LinkReply:
    fields = link.public(base_url)
    if fields["expires_at"] is None:
        del fields["expires_at"]
    return pb.LinkReply(**fields)


class GrpcShortener(rpc.ShortenerServicer):
    def __init__(self, service: ShortenerService):
        self.service = service

    async def execute[T](
        self, context: grpc.aio.ServicerContext, work: Callable[[], Awaitable[T]]
    ) -> T:
        remaining = context.time_remaining()
        limit = self.service.settings.request_timeout_ms / 1000
        if remaining is not None:
            limit = min(limit, remaining)
        try:
            async with asyncio.timeout(limit):
                return await work()
        except ServiceError as exc:
            await context.abort(STATUS_CODES[exc.status], f"{exc.code}: {exc.message}")
        except TimeoutError:
            await context.abort(grpc.StatusCode.DEADLINE_EXCEEDED, "Request deadline exceeded")

    async def CreateLink(self, request, context):  # noqa: N802 - generated gRPC interface
        async def work():
            metadata = dict(context.invocation_metadata())
            owner_id = self.service.authenticate(metadata.get("authorization"))
            try:
                expiry = (
                    datetime.fromisoformat(request.expires_at)
                    if request.HasField("expires_at")
                    else None
                )
            except ValueError as exc:
                raise ServiceError("INVALID_EXPIRY", "Invalid ISO expiration", 400) from exc
            link, replayed = await self.service.create(
                owner_id,
                CreateCommand(request.url, expiry),
                metadata.get("idempotency-key"),
            )
            await context.send_initial_metadata((("idempotency-replayed", str(replayed).lower()),))
            return link_reply(link, self.service.settings.short_base_url)

        return await self.execute(context, work)

    async def ResolveLink(self, request, context):  # noqa: N802
        async def work():
            link = await self.service.resolve(request.code)
            return link_reply(link, self.service.settings.short_base_url)

        return await self.execute(context, work)

    async def GetStats(self, request, context):  # noqa: N802
        async def work():
            metadata = dict(context.invocation_metadata())
            owner_id = self.service.authenticate(metadata.get("authorization"))
            return pb.StatsReply(**await self.service.stats(owner_id, request.code))

        return await self.execute(context, work)


async def start_grpc(service: ShortenerService) -> grpc.aio.Server:
    server = grpc.aio.server(
        maximum_concurrent_rpcs=100,
        options=[("grpc.max_receive_message_length", 16 * 1024)],
    )
    rpc.add_ShortenerServicer_to_server(GrpcShortener(service), server)
    address = f"{service.settings.grpc_host}:{service.settings.grpc_port}"
    if server.add_insecure_port(address) == 0:
        raise RuntimeError(f"Cannot bind gRPC server to {address}")
    await server.start()
    return server
