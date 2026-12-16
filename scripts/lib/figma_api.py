"""Minimal Figma REST client: personal access token, response cache, polite retry on rate limits."""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .common import SkillError, redact

API_BASE = os.environ.get("FIGMA_API_BASE_URL", "https://api.figma.com/v1").rstrip("/")
TIMEOUT = 60
MAX_RETRIES = 3
MAX_WAIT = 60
MAX_IMAGE_BYTES = 50 * 1024 * 1024
USER_AGENT = "design-restore-skill/0.1"
DEPTH_LADDER = (4, 2, 1)
FRONTIER_BATCH_SIZE = 8
LEAF_NODE_TYPES = frozenset({
    "TEXT", "VECTOR", "LINE", "RECTANGLE", "ELLIPSE", "STAR", "REGULAR_POLYGON", "SLICE",
})
DEGRADABLE_HTTP_STATUSES = frozenset({0, 408, 413, 500, 502, 503, 504})


def _is_degradable_error(err: SkillError, *, allow_404: bool = False) -> bool:
    """Return True when a request failed due to timeout/payload size (or multi-ID 404 batch poisoning)."""
    if err.code == "FIGMA_RESPONSE_TOO_LARGE":
        return True
    status = getattr(err, "http_status", None)
    if status in DEGRADABLE_HTTP_STATUSES:
        return True
    if allow_404 and status == 404:
        return True
    return False


def _merge_node_payloads(target: Dict[str, Any], incoming: Dict[str, Any]) -> None:
    """Merge a `/files/:key/nodes` payload into `target`, preserving top-level metadata and nodes."""
    target.setdefault("nodes", {})
    for k, v in (incoming or {}).items():
        if k == "nodes":
            target["nodes"].update(v or {})
        elif k not in target:
            target[k] = v


class FigmaClient:
    """Read-only Figma REST access. Responses are cached under `cache_dir` unless `refresh` is set."""

    def __init__(self, token: str, cache_dir: Optional[Path] = None, refresh: bool = False, transport=None):
        """Initialize the Figma REST client with token, optional disk cache, and transport hook."""
        self._token = token
        self.cache_dir = cache_dir
        self.refresh = refresh
        self._transport = transport or _http_get
        self.requests = 0
        self.cache_hits = 0
        self.layered_fallbacks = 0

    # -------------------------------------------------------------- core

    def _build_url(self, path: str, params: Optional[Dict[str, Any]] = None) -> str:
        query = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})
        return f"{API_BASE}{path}" + (f"?{query}" if query else "")

    def get(self, path: str, params: Optional[Dict[str, Any]] = None, *, cache: bool = True,
            fast_degrade: bool = False) -> Any:
        """Fetch a JSON endpoint from Figma REST API with optional disk caching and fast-degrade mode."""
        url = self._build_url(path, params)
        cached = self._cache_file(url) if cache else None
        if cached and cached.exists() and not self.refresh:
            self.cache_hits += 1
            return json.loads(cached.read_text(encoding="utf-8"))
        payload = self._request(url, fast_degrade=fast_degrade)
        if cached:
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_text(json.dumps(payload), encoding="utf-8")
        return payload

    def _request(self, url: str, *, fast_degrade: bool = False) -> Any:
        attempt = 0
        headers_out = {"X-Figma-Token": self._token, "User-Agent": USER_AGENT}
        while True:
            attempt += 1
            self.requests += 1
            status, headers, body = self._transport(url, headers_out)
            if status == 200:
                try:
                    return json.loads(body.decode("utf-8"))
                except ValueError as error:
                    raise SkillError("FIGMA_BAD_RESPONSE", f"Figma returned invalid JSON: {error}") from None
            if status == 429 and attempt <= MAX_RETRIES:
                time.sleep(_retry_after(headers, attempt))
                continue
            if not fast_degrade and (status >= 500 or status == 0) and attempt <= MAX_RETRIES:
                time.sleep(_retry_after(headers, attempt))
                continue
            raise _http_error(status, body, url)

    def _cache_file(self, url: str) -> Optional[Path]:
        if not self.cache_dir:
            return None
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
        return self.cache_dir / f"{digest}.json"

    def _write_cache_for(self, path: str, params: Optional[Dict[str, Any]], payload: Dict[str, Any]) -> None:
        cached = self._cache_file(self._build_url(path, params))
        if cached:
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_text(json.dumps(payload), encoding="utf-8")

    # -------------------------------------------------------------- endpoints

    def file(self, file_key: str, depth: int = 2) -> Dict[str, Any]:
        """Shallow file structure (Pages, Sections and top-level Frames) with automatic depth=1 fallback."""
        path = f"/files/{_quote(file_key)}"
        try:
            return self.get(path, {"depth": depth}, fast_degrade=(depth > 1))
        except SkillError as err:
            if depth <= 1 or not _is_degradable_error(err, allow_404=False):
                raise
            self.layered_fallbacks += 1
            shallow = self.get(path, {"depth": 1})
            doc = shallow.get("document")
            if not isinstance(doc, dict):
                return shallow
            pages = doc.get("children") or []
            canvas_ids = [
                p["id"] for p in pages
                if isinstance(p, dict) and p.get("id") and p.get("visible", True) is not False
            ]
            if canvas_ids:
                expanded = (self.nodes(file_key, canvas_ids, depth=max(1, depth - 1)).get("nodes") or {})
                new_pages = []
                for p in pages:
                    pid = p.get("id") if isinstance(p, dict) else None
                    exp_doc = (expanded.get(pid) or {}).get("document") if pid else None
                    new_pages.append(exp_doc if isinstance(exp_doc, dict) else p)
                doc["children"] = new_pages
            self._write_cache_for(path, {"depth": depth}, shallow)
            return shallow

    def nodes(self, file_key: str, ids: Iterable[str], geometry: bool = False,
              depth: Optional[int] = None) -> Dict[str, Any]:
        """Fetch one or more node subtrees, auto-splitting batches and degrading depth (4->2->1) on timeout."""
        id_list = list(ids)
        if not id_list:
            params: Dict[str, Any] = {"ids": ""}
            if geometry:
                params["geometry"] = "paths"
            if depth is not None:
                params["depth"] = depth
            return self.get(f"/files/{_quote(file_key)}/nodes", params)

        chunk_size = 25 if depth is not None else 10
        merged: Dict[str, Any] = {"nodes": {}}
        for start in range(0, len(id_list), chunk_size):
            batch = id_list[start:start + chunk_size]
            part = self._fetch_nodes_group(file_key, batch, geometry=geometry, depth=depth)
            _merge_node_payloads(merged, part)
        return merged

    def _node_params(self, batch: List[str], *, geometry: bool, depth: Optional[int]) -> Dict[str, Any]:
        params: Dict[str, Any] = {"ids": ",".join(batch)}
        if geometry:
            params["geometry"] = "paths"
        if depth is not None:
            params["depth"] = depth
        return params

    def _fetch_nodes_group(self, file_key: str, batch: List[str], *, geometry: bool,
                           depth: Optional[int]) -> Dict[str, Any]:
        path = f"/files/{_quote(file_key)}/nodes"
        params = self._node_params(batch, geometry=geometry, depth=depth)
        can_degrade = (len(batch) > 1) or (depth is None) or (depth > 1)
        try:
            return self.get(path, params, fast_degrade=can_degrade)
        except SkillError as err:
            if len(batch) > 1 and _is_degradable_error(err, allow_404=True):
                mid = max(1, len(batch) // 2)
                out: Dict[str, Any] = {"nodes": {}}
                _merge_node_payloads(out, self._fetch_nodes_group(file_key, batch[:mid], geometry=geometry, depth=depth))
                _merge_node_payloads(out, self._fetch_nodes_group(file_key, batch[mid:], geometry=geometry, depth=depth))
                return out
            if len(batch) == 1 and (depth is None or depth > 1) and _is_degradable_error(err, allow_404=False):
                assembled = self._fetch_single_node_layered(
                    file_key, batch[0], geometry=geometry, target_depth=depth,
                )
                self._write_cache_for(path, params, assembled)
                return assembled
            raise

    def _fetch_bounded_batch(self, file_key: str, batch: List[str], *, geometry: bool,
                             step_depth: int) -> List[Tuple[str, Optional[Dict[str, Any]], int, Dict[str, Any]]]:
        """Fetch a frontier batch at `step_depth`, halving batch size or reducing depth down to 1 on timeout."""
        path = f"/files/{_quote(file_key)}/nodes"
        params = self._node_params(batch, geometry=geometry, depth=step_depth)
        can_degrade = (len(batch) > 1) or (step_depth > 1)
        try:
            payload = self.get(path, params, fast_degrade=can_degrade)
            nodes_map = payload.get("nodes") or {}
            top_meta = {k: v for k, v in payload.items() if k != "nodes"}
            return [(nid, nodes_map.get(nid), step_depth, top_meta) for nid in batch]
        except SkillError as err:
            if len(batch) > 1 and _is_degradable_error(err, allow_404=True):
                mid = max(1, len(batch) // 2)
                left = self._fetch_bounded_batch(file_key, batch[:mid], geometry=geometry, step_depth=step_depth)
                right = self._fetch_bounded_batch(file_key, batch[mid:], geometry=geometry, step_depth=step_depth)
                return left + right
            if len(batch) == 1 and step_depth > 1 and _is_degradable_error(err, allow_404=False):
                next_d = next((d for d in DEPTH_LADDER if d < step_depth), 1)
                return self._fetch_bounded_batch(file_key, batch, geometry=geometry, step_depth=next_d)
            raise

    def _fetch_single_node_layered(self, file_key: str, root_id: str, *, geometry: bool = False,
                                   target_depth: Optional[int] = None) -> Dict[str, Any]:
        """Fetch an oversized single node via progressive bounded slices (4 -> 2 -> 1) and stitch the full tree."""
        self.layered_fallbacks += 1
        init_d = next((d for d in DEPTH_LADDER if target_depth is None or d < target_depth), 1)
        init_rows = self._fetch_bounded_batch(file_key, [root_id], geometry=geometry, step_depth=init_d)
        _, root_entry, step_depth, top_meta = init_rows[0]
        if not isinstance(root_entry, dict) or not isinstance(root_entry.get("document"), dict):
            return {**top_meta, "nodes": {root_id: root_entry}}

        docs_by_id: Dict[str, Dict[str, Any]] = {}
        depth_from_root: Dict[str, int] = {root_id: 0}
        complete_ids: set = set()
        expanded_roots: set = {root_id}
        frontier: List[str] = []
        frontier_set: set = set()
        merged_meta: Dict[str, Dict[str, Any]] = {"components": {}, "componentSets": {}, "styles": {}}

        def absorb_entry_meta(entry_obj: Optional[Dict[str, Any]], top_obj: Optional[Dict[str, Any]] = None) -> None:
            for owner in (top_obj, entry_obj):
                if not isinstance(owner, dict):
                    continue
                for field in ("components", "componentSets", "styles"):
                    if isinstance(owner.get(field), dict):
                        merged_meta[field].update(owner[field])

        def ingest(doc: Dict[str, Any], base_depth: int, window_depth: int, dist: int = 0) -> None:
            nid = doc.get("id")
            if not nid:
                return
            abs_depth = base_depth + dist
            depth_from_root.setdefault(nid, abs_depth)
            is_hidden = doc.get("visible") is False
            raw_children = doc.get("children")
            is_leaf = (doc.get("type") in LEAF_NODE_TYPES) and not raw_children

            if target_depth is not None and abs_depth >= target_depth:
                docs_by_id.setdefault(nid, dict(doc))
                complete_ids.add(nid)
                return

            if dist < window_depth:
                node_copy = dict(doc)
                if isinstance(raw_children, list):
                    child_stubs = [c for c in raw_children if isinstance(c, dict) and c.get("id")]
                    node_copy["children"] = child_stubs
                    docs_by_id[nid] = node_copy
                    complete_ids.add(nid)
                    if not is_hidden:
                        for child in child_stubs:
                            ingest(child, base_depth, window_depth, dist + 1)
                else:
                    docs_by_id[nid] = node_copy
                    complete_ids.add(nid)
                return

            # Boundary node at dist == window_depth
            docs_by_id.setdefault(nid, dict(doc))
            if is_leaf or is_hidden:
                complete_ids.add(nid)
            elif nid not in complete_ids and nid not in expanded_roots and nid not in frontier_set:
                frontier.append(nid)
                frontier_set.add(nid)

        absorb_entry_meta(root_entry, top_meta)
        ingest(root_entry["document"], 0, step_depth, 0)

        while frontier:
            batch = frontier[:FRONTIER_BATCH_SIZE]
            frontier = frontier[FRONTIER_BATCH_SIZE:]
            for bid in batch:
                frontier_set.discard(bid)
            window = step_depth
            if target_depth is not None:
                max_needed = max(1, max(target_depth - depth_from_root.get(bid, 0) for bid in batch))
                window = min(window, max_needed)
            fetched = self._fetch_bounded_batch(file_key, batch, geometry=geometry, step_depth=window)
            for fid, f_entry, actual_d, f_top in fetched:
                expanded_roots.add(fid)
                step_depth = min(step_depth, actual_d) if actual_d < window else step_depth
                for k, v in f_top.items():
                    top_meta.setdefault(k, v)
                if isinstance(f_entry, dict) and isinstance(f_entry.get("document"), dict):
                    absorb_entry_meta(f_entry, f_top)
                    ingest(f_entry["document"], depth_from_root.get(fid, 0), actual_d, 0)
                else:
                    complete_ids.add(fid)

        active: set = set()

        def assemble(nid: str) -> Dict[str, Any]:
            node = dict(docs_by_id[nid])
            if nid in active:
                return node
            active.add(nid)
            raw_children = node.get("children")
            if isinstance(raw_children, list):
                node["children"] = [
                    assemble(ch["id"]) if (isinstance(ch, dict) and ch.get("id") in docs_by_id) else ch
                    for ch in raw_children if isinstance(ch, dict)
                ]
            active.remove(nid)
            return node

        assembled_entry: Dict[str, Any] = {
            **{k: v for k, v in root_entry.items() if k not in ("document", "components", "componentSets", "styles")},
            "document": assemble(root_id),
            "components": merged_meta["components"],
            "componentSets": merged_meta["componentSets"],
        }
        if merged_meta["styles"] or "styles" in root_entry:
            assembled_entry["styles"] = merged_meta["styles"]
        out_top = {k: v for k, v in top_meta.items() if k not in ("components", "componentSets", "styles")}
        return {**out_top, "nodes": {root_id: assembled_entry}}

    def images(self, file_key: str, ids: Iterable[str], fmt: str = "png", scale: float = 2,
               absolute_bounds: bool = True, *, fast_degrade: bool = False) -> Dict[str, Optional[str]]:
        """Render URLs for nodes. Never cached: Figma's render URLs expire."""
        ids = list(ids)
        result: Dict[str, Optional[str]] = {}
        for start in range(0, len(ids), 50):
            batch = ids[start:start + 50]
            params = {"ids": ",".join(batch), "format": fmt}
            if fmt != "svg":
                params["scale"] = scale
            else:
                params["svg_outline_text"] = "false"
            if absolute_bounds:
                params["use_absolute_bounds"] = "true"
            payload = self.get(f"/images/{_quote(file_key)}", params, cache=False, fast_degrade=fast_degrade)
            if payload.get("err"):
                raise SkillError("FIGMA_RENDER_FAILED", f"Figma could not render nodes: {payload['err']}")
            result.update(payload.get("images") or {})
        return result

    def image_fills(self, file_key: str) -> Dict[str, str]:
        """Return imageRef -> signed download URL mapping for all bitmap fills in the file."""
        payload = self.get(f"/files/{_quote(file_key)}/images", cache=False)
        return ((payload.get("meta") or {}).get("images")) or {}

    def local_variables(self, file_key: str) -> Optional[Dict[str, Any]]:
        """Variables need an Enterprise plan; any refusal simply means 'not available'."""
        try:
            return self.get(f"/files/{_quote(file_key)}/variables/local")
        except SkillError:
            return None

    def download(self, url: str, target: Path) -> int:
        """Download a rendered image (signed URL, no token header) and return its size."""
        status, _, body = self._transport(url, {"User-Agent": USER_AGENT}, max_bytes=MAX_IMAGE_BYTES)
        if status != 200:
            raise SkillError("FIGMA_DOWNLOAD_FAILED", f"image download failed with HTTP {status}",
                             "rerun the command; render URLs expire after a while")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
        return len(body)


# ------------------------------------------------------------------ http

def _http_get(url: str, headers: Dict[str, str], max_bytes: int = 64 * 1024 * 1024):
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise SkillError("FIGMA_RESPONSE_TOO_LARGE", "response exceeds the size limit",
                                 "fetch a smaller node (a section instead of the whole page)")
            return response.status, dict(response.headers), body
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers or {}), error.read() or b""
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        return 0, {}, redact(str(error)).encode("utf-8")


def _retry_after(headers: Dict[str, str], attempt: int) -> float:
    value = {k.lower(): v for k, v in (headers or {}).items()}.get("retry-after")
    try:
        wait = float(value) if value is not None else 2 ** attempt
    except ValueError:
        wait = 2 ** attempt
    return max(0.5, min(wait, MAX_WAIT))


def _http_error(status: int, body: bytes, url: str) -> SkillError:
    text = redact(body.decode("utf-8", "replace"))[:300]
    where = redact(url.split("?")[0])
    if status == 0:
        err = SkillError("FIGMA_UNREACHABLE", f"cannot reach Figma ({text})", "check the network or proxy settings")
    elif status in (401, 403):
        err = SkillError("FIGMA_FORBIDDEN", f"Figma refused access (HTTP {status}) for {where}",
                         "check that the token is valid, has file read scope, and that your account can open the file")
    elif status == 404:
        err = SkillError("FIGMA_NOT_FOUND", f"file or node not found (HTTP 404) for {where}",
                         "check the file key and node-id in the link")
    elif status == 429:
        err = SkillError("FIGMA_RATE_LIMITED", "Figma rate limit persisted after retries",
                         "wait a minute and rerun; cached responses are reused")
    else:
        err = SkillError("FIGMA_HTTP_ERROR", f"Figma returned HTTP {status}: {text}")
    err.http_status = status  # type: ignore[attr-defined]
    return err


def _quote(value: str) -> str:
    return urllib.parse.quote(value.strip(), safe="")
