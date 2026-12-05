"""Regenerate checked-in gRPC bindings using the locked grpcio-tools version."""

from pathlib import Path

from grpc_tools import protoc

root = Path(__file__).resolve().parents[1]
destination = root / "src/shortener/generated"
result = protoc.main(
    [
        "grpc_tools.protoc",
        f"-I{root / 'proto'}",
        f"--python_out={destination}",
        f"--grpc_python_out={destination}",
        str(root / "proto/shortener.proto"),
    ]
)
if result:
    raise SystemExit(result)
grpc_file = destination / "shortener_pb2_grpc.py"
grpc_file.write_text(
    grpc_file.read_text().replace(
        "import shortener_pb2 as shortener__pb2",
        "from . import shortener_pb2 as shortener__pb2",
    )
)
print("Generated Python bindings in src/shortener/generated")
