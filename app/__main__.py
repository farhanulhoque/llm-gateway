"""`python -m app` starts the gateway."""
import uvicorn

from .settings import get_settings


def main() -> None:
    settings = get_settings()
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
