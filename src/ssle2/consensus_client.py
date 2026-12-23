"""HTTP client helpers shared by every banking API variant (P/L/O).

Mutations are submitted to the PBFT primary and completed only when f+1
distinct replicas return matching replies; reads are served by an f+1
matching-reply query over committed replica state. This keeps the PBFT
ledger the single authoritative state behind all rotated variants.
"""

from __future__ import annotations

import json
import os
import time
import uuid

import httpx

from .config import env_csv


class ConsensusClient:
    def __init__(
        self,
        consensus_urls: list[str] | None = None,
        primary_url: str | None = None,
        f: int | None = None,
        timeout: float = 5.0,
    ) -> None:
        self.urls = [u.rstrip("/") for u in (consensus_urls or env_csv("CONSENSUS_URLS"))]
        self.primary_url = (primary_url or os.environ.get("PRIMARY_URL", "")).rstrip("/")
        self.f = f if f is not None else int(os.environ.get("F", "1"))
        self.timeout = timeout

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=self.timeout)

    # ---- topology discovery ---------------------------------------------
    def discover_primary(self) -> str:
        if self.primary_url:
            return self.primary_url
        if not self.urls:
            raise RuntimeError("no consensus replicas configured")
        with self._client() as client:
            for base in self.urls:
                try:
                    response = client.get(f"{base}/consensus/primary")
                    response.raise_for_status()
                    payload = response.json()
                    primary_id = payload.get("primary_id", "")
                    info = payload.get("nodes", {}).get(primary_id)
                    if info:
                        return info.rstrip("/")
                except httpx.HTTPError:
                    continue
        raise RuntimeError("could not discover the PBFT primary")

    # ---- writes ----------------------------------------------------------
    def submit(self, op: dict, txn: str | None = None) -> dict:
        txn = txn or f"txn-{uuid.uuid4().hex[:12]}"
        primary = self.discover_primary()
        with self._client() as client:
            response = client.post(f"{primary}/consensus/request", json={"op": op, "txn": txn})
            response.raise_for_status()
            submission = response.json()
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            replies = self.collect_replies(txn)
            matching = _matching(replies, self.f + 1)
            if matching is not None:
                return {"txn": txn, "committed": True, "result": matching, "submission": submission}
            time.sleep(0.05)
        return {"txn": txn, "committed": False, "result": None, "submission": submission}

    def collect_replies(self, txn: str) -> dict[str, dict]:
        replies: dict[str, dict] = {}
        with self._client() as client:
            for base in self.urls:
                try:
                    response = client.get(f"{base}/reply/{txn}")
                    if response.status_code != 200:
                        continue
                    payload = response.json()
                    if payload.get("reply") is not None:
                        replies[payload.get("replica", base)] = payload["reply"]
                except httpx.HTTPError:
                    continue
        return replies

    # ---- reads -----------------------------------------------------------
    def read_balance(self, account: str) -> dict:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            counts: dict[str, int] = {}
            with self._client() as client:
                for base in self.urls:
                    try:
                        response = client.get(f"{base}/state/account/{account}")
                        if response.status_code != 200:
                            continue
                        payload = response.json()
                        # Compare only committed state fields; per-replica
                        # metadata must not break the read quorum.
                        canonical = json.dumps(
                            {"account": payload.get("account"), "balance": payload.get("balance")},
                            sort_keys=True,
                        )
                        counts[canonical] = counts.get(canonical, 0) + 1
                    except httpx.HTTPError:
                        continue
            for canonical, count in counts.items():
                if count >= self.f + 1:
                    return json.loads(canonical)
            time.sleep(0.05)
        raise RuntimeError(f"no f+1 matching read quorum for account {account}")


def _matching(replies: dict[str, dict], quorum: int) -> dict | None:
    buckets: dict[str, list[dict]] = {}
    for reply in replies.values():
        key = json.dumps(
            {"txn": reply.get("txn"), "op": reply.get("op"), "rejected": reply.get("rejected", "")},
            sort_keys=True,
        )
        buckets.setdefault(key, []).append(reply)
    for group in buckets.values():
        if len(group) >= quorum:
            return group[0]
    return None
