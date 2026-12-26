"""Reusable HTTPS connections for live speech and language model requests."""

import json

from urllib3 import PoolManager, Timeout


_POOL = PoolManager(num_pools=16, maxsize=8)


def post_json(url: str, body: dict, headers: dict[str, str], *, timeout: float,
              max_bytes: int) -> tuple[int, bytes]:
    response = _POOL.request(
        "POST", url,
        body=json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode(),
        headers={"Content-Type": "application/json", **headers},
        timeout=Timeout(total=timeout),
        retries=False,
        redirect=False,
        preload_content=False,
    )
    try:
        return response.status, response.read(max_bytes + 1)
    finally:
        # A fully read response returns its socket to the pool. Close an
        # incomplete response before releasing its slot.
        response.close()
        response.release_conn()
