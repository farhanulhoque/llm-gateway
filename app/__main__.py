"""`python -m app` starts the gateway."""
import uvicorn

from .settings import get_settings


def main() -> None:
    settings = get_settings()
    # 127.0.0.1 rather than "localhost": on Windows "localhost" tries IPv6 (::1)
    # first, which costs ~200ms per new connection when we are bound to IPv4.
    shown = "127.0.0.1" if settings.host in ("0.0.0.0", "127.0.0.1", "") else settings.host
    print(f"Console: http://{shown}:{settings.port}/", flush=True)
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        log_config=None,       # use the gateway's own logging setup
        access_log=False,      # per-request access logs cost real throughput
        # Keep idle client connections open longer than typical load-balancer
        # idle timeouts (60s), so the LB never reuses a connection we just closed.
        timeout_keep_alive=75,
    )


if __name__ == "__main__":
    main()
