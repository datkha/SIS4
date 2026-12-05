# Protocol decision

## Context

My SIS 1 design is a browser-facing URL shortener with HTTP redirects, link creation and approximate statistics. Its planning targets were approximately 5,000 reads/s, 100 creations/s, 100M stored links and redirect p99 below 50 ms. These are design inputs, not measured properties of this prototype.

The SIS 2 syllabus requests idempotency, timeouts, retries and latency/payload measurements against REST/JSON. The instructor's supplied clarification permits REST when the choice is justified and compared with gRPC. I therefore implement both interfaces while retaining HTTP/REST for actual browser use.

## Decision

Use HTTP `302 Location` for public navigation and REST/JSON for creation/statistics. Implement gRPC/Protobuf for equivalent machine-to-machine create, resolve and statistics operations. All adapters call the same service and repository.

| Criterion | HTTP and REST/JSON | gRPC/Protobuf |
|---|---|---|
| Opening an ordinary short link | Native browser redirect | Requires a client or gateway; not a direct browser 302 |
| Manual debugging | curl and readable JSON | Schema and gRPC tooling |
| Request/response schema | Pydantic validation and OpenAPI | Explicit Protobuf schema and generated stubs |
| Serialization | JSON fields and textual values | Binary field encoding |
| Connection behavior in this test | HTTP/1.1 persistent connection pool | gRPC over HTTP/2 channel |
| Typical fit | Public browser-facing interface | Internal typed RPC interface |

I do not use WebSocket because the workload is request/response plus browser navigation. Persistent bidirectional messaging is not needed. I do not introduce streaming merely to make the protocol appear more advanced.

## Evidence and limits

See MEASUREMENTS.md and the underlying raw JSON. I compare `GET /api/v1/links/{code}` with `ResolveLink`, and `POST /api/v1/links` with `CreateLink`. They use equivalent fields and side effects. Public 302 latency is measured separately; comparing its empty body to a full Protobuf link would be misleading.

Any measured speed difference belongs to these concrete Python stacks, localhost conditions and test settings. It does not isolate serialization from HTTP version, request parsing, connection multiplexing or client scheduling. Application body sizes exclude transport framing and headers. A smaller Protobuf body is not a complete network bandwidth measurement.

If a future internal service needs many typed RPC calls, gRPC is a reasonable option. It does not replace browser redirects in this service. The final choice balances browser compatibility, operational simplicity and measured costs.
