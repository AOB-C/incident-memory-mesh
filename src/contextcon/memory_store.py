"""Shared-memory store abstraction over a Meko datapack.

Meko is reached over an MCP endpoint (https://mcp.mekodata.ai/mcp).
This module defines the interface the agents depend on and ships two
implementations: a local in-memory stand-in for offline runs/tests, and
``MekoMCPStore`` mapping every method onto real Meko MCP tools.
Agents and the orchestrator do not change between the two.

Datapack concepts modelled here (mirroring the intended Meko surface):
- conversations : per-incident message threads between agents
- memory        : episodic records ("we saw fault X, root cause was Y")
- knowledge     : distilled, reusable facts / runbook entries
- decision traces: why an agent chose a diagnosis / fix (auditable chain)
- artifacts     : concrete outputs, e.g. a repair script / fix plan
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import socket
import ssl
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from urllib.parse import urlparse


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_]+", text.lower()))


def _score(query: str, text: str) -> int:
    """Keyword-overlap score; enough for the synthetic demo, not semantic search."""
    return len(_tokens(query) & _tokens(text))


@dataclass
class Record:
    id: str
    kind: str  # memory | knowledge | artifact | decision_trace
    title: str
    body: str
    tags: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)


class SharedMemoryStore(ABC):
    """Interface every backend (in-memory now, Meko MCP later) must satisfy."""

    # --- conversations -------------------------------------------------
    @abstractmethod
    def create_conversation(self, title: str) -> str: ...

    @abstractmethod
    def add_message(self, conversation_id: str, author: str, content: str) -> None: ...

    @abstractmethod
    def get_conversation(self, conversation_id: str) -> list[dict]: ...

    # --- memory / knowledge ---------------------------------------------
    @abstractmethod
    def put_memory(self, title: str, body: str, tags: list[str] | None = None,
                   metadata: dict | None = None) -> Record: ...

    @abstractmethod
    def search_memory(self, query: str, limit: int = 3) -> list[Record]: ...

    @abstractmethod
    def put_knowledge(self, title: str, body: str, tags: list[str] | None = None,
                      metadata: dict | None = None) -> Record: ...

    @abstractmethod
    def search_knowledge(self, query: str, limit: int = 3) -> list[Record]: ...

    # --- decision traces --------------------------------------------------
    @abstractmethod
    def record_decision_trace(self, title: str, body: str,
                              metadata: dict | None = None) -> Record: ...

    @abstractmethod
    def get_decision_traces(self) -> list[Record]: ...

    # --- artifacts ---------------------------------------------------------
    @abstractmethod
    def put_artifact(self, title: str, body: str, tags: list[str] | None = None,
                     metadata: dict | None = None) -> Record: ...

    @abstractmethod
    def search_artifacts(self, query: str, limit: int = 3) -> list[Record]: ...


class InMemorySharedMemoryStore(SharedMemoryStore):
    """Process-local stand-in for a Meko datapack. No persistence, no network."""

    def __init__(self) -> None:
        self._conversations: dict[str, list[dict]] = {}
        self._memory: list[Record] = []
        self._knowledge: list[Record] = []
        self._traces: list[Record] = []
        self._artifacts: list[Record] = []

    # conversations
    def create_conversation(self, title: str) -> str:
        cid = f"conv-{uuid.uuid4().hex[:8]}"
        self._conversations[cid] = [{"author": "system", "content": title}]
        return cid

    def add_message(self, conversation_id: str, author: str, content: str) -> None:
        self._conversations.setdefault(conversation_id, []).append(
            {"author": author, "content": content}
        )

    def get_conversation(self, conversation_id: str) -> list[dict]:
        return list(self._conversations.get(conversation_id, []))

    # helpers
    @staticmethod
    def _put(bucket: list[Record], kind: str, title: str, body: str,
             tags: list[str] | None, metadata: dict | None) -> Record:
        rec = Record(
            id=f"{kind}-{uuid.uuid4().hex[:8]}",
            kind=kind,
            title=title,
            body=body,
            tags=list(tags or []),
            metadata=dict(metadata or {}),
        )
        bucket.append(rec)
        return rec

    @staticmethod
    def _search(bucket: list[Record], query: str, limit: int) -> list[Record]:
        scored = [
            (_score(query, f"{r.title} {r.body} {' '.join(r.tags)}"), r)
            for r in bucket
        ]
        hits = [r for s, r in sorted(scored, key=lambda x: -x[0]) if s > 0]
        return hits[:limit]

    # memory / knowledge
    def put_memory(self, title, body, tags=None, metadata=None):
        return self._put(self._memory, "memory", title, body, tags, metadata)

    def search_memory(self, query, limit=3):
        return self._search(self._memory, query, limit)

    def put_knowledge(self, title, body, tags=None, metadata=None):
        return self._put(self._knowledge, "knowledge", title, body, tags, metadata)

    def search_knowledge(self, query, limit=3):
        return self._search(self._knowledge, query, limit)

    # decision traces
    def record_decision_trace(self, title, body, metadata=None):
        return self._put(self._traces, "decision_trace", title, body, None, metadata)

    def get_decision_traces(self):
        return list(self._traces)

    # artifacts
    def put_artifact(self, title, body, tags=None, metadata=None):
        return self._put(self._artifacts, "artifact", title, body, tags, metadata)

    def search_artifacts(self, query, limit=3):
        return self._search(self._artifacts, query, limit)


class MekoMCPStore(SharedMemoryStore):
    """Real Meko MCP backend (datapack = shared memory for the agents).

    Method -> Meko MCP tool mapping (verified against tools/list,
    Meko MCP server 3.2.4; every tool needs a conversation_id first):

    - create_conversation   -> conversation_create
    - add_message           -> conversation_add_message
    - get_conversation      -> conversation_get (include_messages)
    - put_memory            -> memory_add (kind/tags/run in metadata + header)
    - search_memory         -> memory_search, filtered to kind=memory
    - put_knowledge         -> knowledgebase_upload_document (presigned S3
                               POST) + knowledgebase_document_status poll
    - search_knowledge      -> knowledgebase_search
    - record_decision_trace -> memory_add with kind=decision_trace
                               (Meko has no dedicated trace tool; traces are
                               also nested in the conversation trace)
    - get_decision_traces   -> memory_search filtered to kind=decision_trace,
                               merged with this process's recorded traces
                               (memory_search has a relevance floor, so the
                               local merge keeps the audit count complete;
                               hit/miss decisions never use the local copy)
    - put_artifact          -> artifact_put (real file in the datapack) plus
                               a memory_add pointer (kind=artifact, carrying
                               the content hash) because Meko artifacts are
                               fetch-by-hash only, with no search tool
    - search_artifacts      -> memory_search filtered to kind=artifact

    Records are scoped to ``run_id`` (generated per store instance unless
    given; pass ``run_id=None`` to disable) via metadata, so re-running the
    demo against the same datapack still measures a true first occurrence
    instead of hitting the previous run's memories.

    Transport is pure stdlib: HTTPS POST of JSON-RPC, optionally through a
    SOCKS5 proxy (``proxy="socks5h://127.0.0.1:1080"``) for networks where
    the MCP endpoint is only reachable via a residential exit. The API key
    is sent as a Bearer header and never logged.
    """

    def __init__(self, endpoint: str, api_key: str,
                 datapack_id: str | None = None,
                 proxy: str | None = None,
                 agent_id: str = "incident-memory-mesh",
                 run_id: str | None = "auto",
                 kb_poll_timeout_s: float = 90.0,
                 s3_proxy: str | None = None,
                 tool_caller=None) -> None:
        self.endpoint = endpoint
        self._api_key = api_key
        self.datapack_id = datapack_id
        self.proxy = proxy
        self.agent_id = agent_id
        self.run_id = uuid.uuid4().hex[:8] if run_id == "auto" else run_id
        self.kb_poll_timeout_s = kb_poll_timeout_s
        # KB documents upload to a presigned S3 URL, which may need a
        # different exit than the MCP endpoint (observed: MCP reachable
        # only via residential SOCKS5, S3 only via the HTTP proxy).
        # None = same route as MCP; pass a proxy URL to split exits.
        self.s3_proxy = s3_proxy if s3_proxy is not None else proxy
        self._tool_caller = tool_caller  # injectable for offline unit tests
        self._initialized = False
        self._rpc_id = 0
        self.current_conversation_id: str | None = None
        self.tool_calls: dict[str, int] = {}
        self._local_traces: list[Record] = []

    # --- transport -------------------------------------------------------
    def _http_post(self, url: str, body: bytes,
                   headers: dict[str, str],
                   proxy: str | None = "default") -> tuple[int, bytes]:
        """Minimal HTTPS POST (optional SOCKS5 / HTTP CONNECT), stdlib only."""
        u = urlparse(url)
        host, port = u.hostname, u.port or 443
        path = u.path or "/"
        if u.query:
            path += "?" + u.query
        proxy = self.proxy if proxy == "default" else proxy
        if proxy and urlparse(proxy).scheme in ("http", "https"):
            pu = urlparse(proxy)
            sock = socket.create_connection((pu.hostname, pu.port or 8080),
                                            timeout=30)
            connect = [f"CONNECT {host}:{port} HTTP/1.1",
                       f"Host: {host}:{port}"]
            if pu.username:
                cred = base64.b64encode(
                    f"{pu.username}:{pu.password or ''}".encode()).decode()
                connect.append(f"Proxy-Authorization: Basic {cred}")
            sock.sendall(("\r\n".join(connect) + "\r\n\r\n").encode())
            resp = b""
            while b"\r\n\r\n" not in resp:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                resp += chunk
            if b" 200" not in resp.split(b"\r\n", 1)[0]:
                raise RuntimeError(
                    f"HTTP proxy CONNECT failed: {resp[:200]!r}")
        elif proxy:
            pu = urlparse(proxy)
            sock = socket.create_connection((pu.hostname, pu.port or 1080),
                                            timeout=30)
            # SOCKS5 greeting (no auth) + CONNECT with domain name (socks5h)
            sock.sendall(b"\x05\x01\x00")
            if sock.recv(2) != b"\x05\x00":
                raise RuntimeError("SOCKS5 proxy refused no-auth handshake")
            hb = host.encode()
            sock.sendall(b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb
                         + port.to_bytes(2, "big"))
            head = sock.recv(4)
            if len(head) < 4 or head[1] != 0:
                raise RuntimeError(f"SOCKS5 CONNECT failed: {head!r}")
            atyp = head[3]
            if atyp == 1:
                sock.recv(4)
            elif atyp == 3:
                sock.recv(sock.recv(1)[0])
            elif atyp == 4:
                sock.recv(16)
            sock.recv(2)
        else:
            sock = socket.create_connection((host, port), timeout=30)
        sock.settimeout(60)
        ctx = ssl.create_default_context()
        # Pin HTTP/1.1: some exits reset TLS when h2 is offered via ALPN
        # (observed on the S3 KB-upload host through a residential SOCKS5).
        ctx.set_alpn_protocols(["http/1.1"])
        tls = ctx.wrap_socket(sock, server_hostname=host)
        req = [f"POST {path} HTTP/1.1", f"Host: {host}",
               f"Content-Length: {len(body)}", "Connection: close"]
        req += [f"{k}: {v}" for k, v in headers.items()]
        tls.sendall(("\r\n".join(req) + "\r\n\r\n").encode() + body)
        chunks = []
        while True:
            data = tls.recv(65536)
            if not data:
                break
            chunks.append(data)
        tls.close()
        raw = b"".join(chunks)
        head, _, payload = raw.partition(b"\r\n\r\n")
        status = int(head.split(b" ", 2)[1])
        if b"transfer-encoding: chunked" in head.lower():
            out, rest = b"", payload
            while True:
                line, _, rest = rest.partition(b"\r\n")
                size = int(line.strip() or b"0", 16)
                if size == 0:
                    break
                out += rest[:size]
                rest = rest[size + 2:]
            payload = out
        return status, payload

    def _rpc(self, method: str, params: dict | None = None,
             notify: bool = False):
        self._rpc_id += 1
        payload: dict = {"jsonrpc": "2.0", "method": method}
        if not notify:
            payload["id"] = self._rpc_id
        if params is not None:
            payload["params"] = params
        status, body = self._http_post(
            self.endpoint, json.dumps(payload).encode(),
            {"Content-Type": "application/json",
             "Accept": "application/json, text/event-stream",
             "Authorization": f"Bearer {self._api_key}"})
        text = body.decode("utf-8", "replace").strip()
        if status >= 400:
            raise RuntimeError(f"Meko MCP {method} HTTP {status}: {text[:300]}")
        datas = [ln[5:].strip() for ln in text.splitlines()
                 if ln.startswith("data:")]
        if datas:
            text = datas[-1]
        if not text:
            return None
        resp = json.loads(text)
        if isinstance(resp, dict) and resp.get("error"):
            raise RuntimeError(f"Meko MCP {method} error: {resp['error']}")
        return resp.get("result") if isinstance(resp, dict) else resp

    def _ensure_init(self) -> None:
        if self._initialized or self._tool_caller is not None:
            self._initialized = True
            return
        self._rpc("initialize", {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "incident-memory-mesh", "version": "0.1"}})
        self._rpc("notifications/initialized", {}, notify=True)
        self._initialized = True

    def _call(self, tool: str, args: dict):
        """Call one MCP tool; return its parsed JSON payload (or raw text)."""
        self._ensure_init()
        self.tool_calls[tool] = self.tool_calls.get(tool, 0) + 1
        if self._tool_caller is not None:
            return self._tool_caller(tool, args)
        result = self._rpc("tools/call", {"name": tool, "arguments": args})
        if isinstance(result, dict) and result.get("isError"):
            raise RuntimeError(f"Meko tool {tool} error: {str(result)[:400]}")
        content = (result or {}).get("content") or []
        texts = [c.get("text", "") for c in content if c.get("type") == "text"]
        if not texts:
            return result
        joined = "\n".join(texts)
        try:
            return json.loads(joined)
        except json.JSONDecodeError:
            return joined

    # --- helpers -----------------------------------------------------------
    def _base_args(self) -> dict:
        args = {"agent_id": self.agent_id}
        if self.datapack_id:
            args["datapack_id"] = self.datapack_id
        return args

    def _require_conversation(self) -> str:
        if not self.current_conversation_id:
            raise RuntimeError(
                "Meko tools need a conversation first: call "
                "create_conversation() before search/write methods")
        return self.current_conversation_id

    def _header(self, kind: str, title: str, tags: list[str]) -> str:
        return (f"[incident-memory-mesh] record_kind: {kind}\n"
                f"title: {title}\ntags: {', '.join(tags)}\n"
                f"run_id: {self.run_id or '-'}\n---\n")

    def _metadata(self, kind: str, tags: list[str],
                  metadata: dict | None) -> str:
        meta = dict(metadata or {})
        meta.update({"kind": kind, "tags": list(tags), "run_id": self.run_id})
        return json.dumps(meta)

    def _memory_add(self, kind: str, title: str, body: str,
                    tags: list[str], metadata: dict | None) -> Record:
        cid = self._require_conversation()
        text = self._header(kind, title, tags) + body
        resp = self._call("memory_add", {
            "text": text, "conversation_id": cid,
            "metadata": self._metadata(kind, tags, metadata),
            **self._base_args()})
        rec_id = f"{kind}-unknown"
        results = (resp or {}).get("results") if isinstance(resp, dict) else None
        if results and isinstance(results[0], dict) and results[0].get("id"):
            rec_id = results[0]["id"]
        return Record(id=rec_id, kind=kind, title=title, body=body,
                      tags=list(tags), metadata=dict(metadata or {}))

    def _parse_memory_results(self, resp, want_kind: str) -> list[Record]:
        results = []
        if isinstance(resp, dict):
            results = resp.get("results") or resp.get("memories") or []
        records = []
        for item in results:
            if not isinstance(item, dict):
                continue
            text = item.get("memory") or item.get("text") or ""
            meta = item.get("metadata") or {}
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except json.JSONDecodeError:
                    meta = {}
            kind = meta.get("kind")
            tags = list(meta.get("tags") or [])
            title = ""
            m = re.search(r"record_kind:\s*(\S+)", text)
            if kind is None and m:
                kind = m.group(1)
            m = re.search(r"^title:\s*(.+)$", text, re.M)
            if m:
                title = m.group(1).strip()
            if not tags:
                m = re.search(r"^tags:\s*(.+)$", text, re.M)
                if m:
                    tags = [t.strip() for t in m.group(1).split(",") if t.strip()]
            run = meta.get("run_id")
            if run is None:
                m = re.search(r"^run_id:\s*(\S+)$", text, re.M)
                run = m.group(1) if m else None
            if kind != want_kind:
                continue
            if self.run_id and run not in (None, self.run_id):
                continue
            if self.run_id and run is None:
                continue  # unscoped record: not from this run, do not trust
            records.append(Record(
                id=item.get("id", f"{want_kind}-unknown"), kind=want_kind,
                title=title, body=text, tags=tags, metadata=meta))
        return records

    def _memory_search(self, query: str, want_kind: str,
                       limit: int) -> list[Record]:
        cid = self._require_conversation()
        resp = self._call("memory_search", {
            "query": query, "conversation_id": cid,
            "limit": max(limit * 4, 10), **self._base_args()})
        return self._parse_memory_results(resp, want_kind)[:limit]

    # --- conversations -----------------------------------------------------
    def create_conversation(self, title: str) -> str:
        resp = self._call("conversation_create", {
            "title": title,
            "metadata": json.dumps({"run_id": self.run_id}),
            **self._base_args()})
        cid = None
        if isinstance(resp, dict):
            cid = resp.get("id") or resp.get("conversation_id")
        if not cid:
            raise RuntimeError(f"conversation_create returned no id: {str(resp)[:300]}")
        self.current_conversation_id = cid
        return cid

    def add_message(self, conversation_id: str, author: str,
                    content: str) -> None:
        self._call("conversation_add_message", {
            "conversation_id": conversation_id,
            "input": f"[{author}] incident update",
            "output": content, **self._base_args()})

    def get_conversation(self, conversation_id: str) -> list[dict]:
        resp = self._call("conversation_get", {
            "conversation_id": conversation_id, "include_messages": True,
            **self._base_args()})
        messages = []
        if isinstance(resp, dict):
            messages = (resp.get("messages") or resp.get("turns")
                        or resp.get("history") or [])
        out = []
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            inp = msg.get("input") or msg.get("prompt") or ""
            author = "agent"
            m = re.match(r"\[(.+?)\]", inp)
            if m:
                author = m.group(1)
            out.append({"author": author,
                        "content": msg.get("output") or msg.get("response") or ""})
        return out

    # --- memory / knowledge --------------------------------------------------
    def put_memory(self, title, body, tags=None, metadata=None):
        return self._memory_add("memory", title, body, list(tags or []),
                                metadata)

    def search_memory(self, query, limit=3):
        return self._memory_search(query, "memory", limit)

    def put_knowledge(self, title, body, tags=None, metadata=None):
        tags = list(tags or [])
        cid = self._require_conversation()
        doc = (self._header("knowledge", title, tags) + body).encode()
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48]
        filename = f"{slug}-{self.run_id or 'run'}.md"
        resp = self._call("knowledgebase_upload_document", {
            "filename": filename, "size": len(doc),
            "content_hash": hashlib.sha256(doc).hexdigest(),
            "content_head_base64": base64.b64encode(doc[:3072]).decode(),
            "conversation_id": cid, **self._base_args()})
        if not isinstance(resp, dict):
            raise RuntimeError(f"knowledgebase_upload_document: {str(resp)[:300]}")
        key = resp.get("key") or resp.get("document_key") or ""
        if not resp.get("already_uploaded"):
            url, fields = resp.get("url"), resp.get("fields") or {}
            if not url:
                raise RuntimeError(
                    f"knowledgebase_upload_document returned no url: {str(resp)[:300]}")
            self._s3_post(url, fields, filename, doc)
        self._poll_kb_status(key)
        return Record(id=key or f"knowledge-{filename}", kind="knowledge",
                      title=title, body=body, tags=tags,
                      metadata=dict(metadata or {}))

    def _s3_post(self, url: str, fields: dict, filename: str,
                 doc: bytes) -> None:
        boundary = "----incident-memory-mesh-" + uuid.uuid4().hex
        parts = []
        for k, v in fields.items():  # order matters: fields first, file last
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; "
                         f'name="{k}"\r\n\r\n{v}\r\n'.encode())
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; "
                     f'name="file"; filename="{filename}"\r\n'
                     "Content-Type: text/markdown\r\n\r\n".encode())
        body = b"".join(parts) + doc + f"\r\n--{boundary}--\r\n".encode()
        if self._tool_caller is not None:
            return
        status, payload = self._http_post(
            url, body,
            {"Content-Type": f"multipart/form-data; boundary={boundary}"},
            proxy=self.s3_proxy)
        if status >= 300:
            raise RuntimeError(
                f"KB S3 upload HTTP {status}: {payload[:300]!r}")

    def _poll_kb_status(self, key: str) -> None:
        if not key:
            return
        deadline = time.time() + self.kb_poll_timeout_s
        while time.time() < deadline:
            resp = self._call("knowledgebase_document_status", {
                "document_key": key,
                "conversation_id": self._require_conversation(),
                **self._base_args()})
            state = ""
            if isinstance(resp, dict):
                state = str(resp.get("state") or resp.get("status") or "").lower()
            if any(w in state for w in ("index", "ready", "complete",
                                        "done", "success")):
                return
            if any(w in state for w in ("fail", "error")):
                raise RuntimeError(f"KB indexing failed: {str(resp)[:300]}")
            time.sleep(5)
        # Not fatal: memory hit still drives the demo; KB may index later.

    def search_knowledge(self, query, limit=3):
        cid = self._require_conversation()
        if not self.datapack_id:
            raise RuntimeError("knowledgebase_search requires datapack_id")
        resp = self._call("knowledgebase_search", {
            "query": query, "conversation_id": cid,
            "datapack_id": self.datapack_id, "agent_id": self.agent_id,
            "limit": max(limit * 4, 10)})
        items = []
        if isinstance(resp, dict):
            items = (resp.get("results") or resp.get("documents")
                     or resp.get("hits") or resp.get("chunks") or [])
        elif isinstance(resp, list):
            items = resp
        query_token = query.split()[0] if query.split() else ""
        records = []
        for item in items:
            if not isinstance(item, dict):
                continue
            text = (item.get("chunk_text") or item.get("content")
                    or item.get("text") or item.get("chunk")
                    or item.get("passage") or "")
            filename = item.get("filename") or item.get("document_name") or ""
            # KB chunking flattens our header onto one line, e.g.
            # "Section: [incident-memory-mesh] record_kind: knowledge
            #  title: Runbook: X tags: X run_id: abc123"
            tags: list[str] = []
            m = re.search(r"tags:\s*([a-z0-9_, ]+?)(?:\s+run_id:|\n|$)",
                          text)
            if m:
                tags = [t.strip() for t in m.group(1).split(",") if t.strip()]
            run = None
            m = re.search(r"run_id:\s*(\S+)", text)
            if m:
                run = m.group(1)
            if self.run_id and run not in (None, self.run_id):
                continue
            if not tags and query_token and (
                    query_token in text or query_token in filename):
                tags = [query_token]
            title = ""
            m = re.search(r"title:\s*(.+?)(?:\s+tags:|\n|$)", text)
            if m:
                title = m.group(1).strip()
            records.append(Record(
                id=str(item.get("document_id") or item.get("id")
                       or "knowledge-unknown"),
                kind="knowledge", title=title or filename, body=text,
                tags=tags, metadata={"match_type": item.get("match_type")}))
        return records[:limit]

    # --- decision traces -------------------------------------------------------
    def record_decision_trace(self, title, body, metadata=None):
        rec = self._memory_add("decision_trace", title, body, [], metadata)
        self._local_traces.append(rec)
        return rec

    def get_decision_traces(self):
        found = self._memory_search(
            "incident-memory-mesh decision_trace diagnosis repair",
            "decision_trace", limit=20)
        by_title = {r.title: r for r in found}
        for rec in self._local_traces:
            by_title.setdefault(rec.title, rec)
        return list(by_title.values())

    # --- artifacts ---------------------------------------------------------------
    def put_artifact(self, title, body, tags=None, metadata=None):
        tags = list(tags or [])
        cid = self._require_conversation()
        doc = (self._header("artifact", title, tags) + body).encode()
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48]
        resp = self._call("artifact_put", {
            "filename": f"{slug}-{self.run_id or 'run'}.md",
            "content_base64": base64.b64encode(doc).decode(),
            "content_type": "text/markdown", "conversation_id": cid,
            **self._base_args()})
        content_hash = ""
        if isinstance(resp, dict):
            content_hash = str(resp.get("content_hash") or resp.get("hash")
                               or resp.get("id") or "")
        meta = dict(metadata or {})
        meta["artifact_content_hash"] = content_hash
        # Searchable pointer: artifacts themselves are fetch-by-hash only.
        pointer = self._memory_add(
            "artifact", title,
            body + f"\nArtifact content hash: {content_hash}",
            tags, meta)
        return Record(id=content_hash or pointer.id, kind="artifact",
                      title=title, body=body, tags=tags, metadata=meta)

    def search_artifacts(self, query, limit=3):
        return self._memory_search(query, "artifact", limit)
