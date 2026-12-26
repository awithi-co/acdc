"""Same-user Unix socket transport between session brokers."""

import asyncio
import json
from pathlib import Path
import re

from platform_compat import is_private_dir, make_private_dir, open_unix_connection

UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
PEER_ID = re.compile(r"(claude|codex)-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
LINE_LIMIT = 65536


def ensure_root(root):
    """Create the private runtime directory; another user must not own it."""
    root = Path(root)
    make_private_dir(root)
    if not is_private_dir(root):
        raise ValueError(
            f"{root} would hold session messages, but it is a link or other accounts have "
            "access to it. Remove their access, or set ACDC_RELAY_DIR to a directory that does "
            "not exist yet: ACDC creates it with access for you only."
        )


class Relay:
    """A socket client; SessionRelay adds the listening side."""

    def __init__(self, root):
        self.root = Path(root)

    async def request(self, peer_id, data, timeout=35):
        if not isinstance(peer_id, str) or not PEER_ID.fullmatch(peer_id):
            raise ValueError("Select an exact peer ID from list_peers")
        writer = None
        try:
            async with asyncio.timeout(timeout):
                reader, writer = await open_unix_connection(
                    self.root / f"{peer_id}.sock", limit=LINE_LIMIT
                )
                writer.write(json.dumps(data, ensure_ascii=False).encode() + b"\n")
                await writer.drain()
                result = json.loads(await reader.readline())
        except (OSError, TimeoutError, json.JSONDecodeError) as error:
            raise ConnectionError(
                "Peer did not answer; delivery outcome unknown. Refresh list_peers."
            ) from error
        finally:
            if writer:
                writer.close()
                try:
                    await writer.wait_closed()
                except OSError:
                    pass
        if "error" in result:
            raise ValueError(result["error"])
        return result["result"]

    async def peers(self):
        async def inspect(path):
            try:
                return await self.request(path.stem, {"op": "describe"}, timeout=1)
            except (ValueError, ConnectionError):
                return None

        rows = await asyncio.gather(*map(inspect, self.root.glob("*.sock")))
        return [row for row in rows if row]
