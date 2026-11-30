"""Optional FastAPI management API and small live dashboard."""

from __future__ import annotations

import argparse
import os
from contextlib import asynccontextmanager

from pyscale.server import PyScaleServer, ServerConfig


def create_app(config: ServerConfig | None = None):
    try:
        from fastapi import FastAPI
        from fastapi.responses import HTMLResponse, PlainTextResponse
    except ImportError as exc:
        raise RuntimeError(
            "Install PyScale with the 'management' extra to use the HTTP API"
        ) from exc

    settings = config or ServerConfig()
    state: dict[str, PyScaleServer] = {}

    @asynccontextmanager
    async def lifespan(_app):
        server = PyScaleServer(settings)
        await server.start()
        state["server"] = server
        try:
            yield
        finally:
            await server.close()
            state.clear()

    app = FastAPI(title="PyScale Management", version="0.1.0", lifespan=lifespan)

    @app.get("/health/live")
    def live():
        return {"status": "alive"}

    @app.get("/health/ready")
    def ready():
        return {"status": "ready" if "server" in state else "starting"}

    @app.get("/stats")
    def stats():
        server = state.get("server")
        if server is None:
            return {"status": "starting"}
        return {
            "keys": len(server.store),
            "memory_bytes": server.store.memory_bytes,
            "store": dict(server.store.stats),
            "commands_processed": server.dispatcher.commands_processed,
            "command_errors": server.dispatcher.command_errors,
            "connections": server.metrics.snapshot(server.active_clients),
            "rate_limit": {
                "allowed": server.dispatcher.limiter.allowed,
                "denied": server.dispatcher.limiter.denied,
            },
            "pubsub_dropped_messages": server.metrics.pubsub_dropped,
        }

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics():
        values = stats()
        lines = []
        for section, items in values.items():
            if isinstance(items, dict):
                lines.extend(f"pyscale_{section}_{key} {value}" for key, value in items.items())
            elif isinstance(items, (int, float)):
                lines.append(f"pyscale_{section} {items}")
        return "\n".join(lines) + "\n"

    @app.get("/config")
    def public_config():
        return {
            "tcp_host": settings.host,
            "tcp_port": settings.port,
            "max_clients": settings.max_clients,
            "max_items": settings.max_items,
            "max_memory_bytes": settings.max_memory_bytes,
            "eviction_policy": settings.eviction_policy,
            "aof_enabled": settings.aof_path is not None,
            "authentication_enabled": settings.password is not None,
        }

    @app.get("/", response_class=HTMLResponse)
    def dashboard():
        return """<!doctype html>
<meta name="viewport" content="width=device-width">
<title>PyScale</title>
<style>
body { font: 16px system-ui; background: #101827; color: #e6edf7; margin: 3rem }
h1 { color: #72d6c9 }
pre { padding: 1.2rem; background: #1b283b; border-radius: 12px; overflow: auto }
</style>
<h1>PyScale</h1>
<p>Live local server metrics · refreshes every 2 seconds</p>
<pre id="stats">Loading…</pre>
<script>
async function update() {
  try {
    const response = await fetch('/stats');
    document.querySelector('#stats').textContent = JSON.stringify(await response.json(), null, 2);
  } catch (error) {
    document.querySelector('#stats').textContent = 'Management API unavailable';
  }
}
update();
setInterval(update, 2000);
</script>"""

    return app


def main() -> None:
    try:
        import uvicorn
    except ImportError as exc:
        raise SystemExit(
            "Install PyScale with the 'management' extra: pip install -e .[management]"
        ) from exc
    parser = argparse.ArgumentParser(description="Run PyScale TCP server and management dashboard")
    parser.add_argument("--host", default="127.0.0.1", help="management bind host")
    parser.add_argument("--port", type=int, default=8000, help="management HTTP port")
    parser.add_argument("--tcp-host", default="127.0.0.1")
    parser.add_argument("--tcp-port", type=int, default=6380)
    parser.add_argument("--aof-path")
    parser.add_argument("--password-env", default="PYSCALE_PASSWORD")
    args = parser.parse_args()
    password = os.environ.get(args.password_env)
    config = ServerConfig(
        host=args.tcp_host, port=args.tcp_port, aof_path=args.aof_path, password=password
    )
    uvicorn.run(create_app(config), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
