#!/usr/bin/env python3
"""Read-only task ledger, wave parallelism planner & batch prefetcher for multi-screen restorations.

Never blocks any other script. Records split sub-tasks (with optional @scope file boundaries and ^dependsOn
task edges) in .design-to-code/tasks.json, plans conflict-free execution waves, batch-prefetches Figma
bundles in parallel, and derives live status from real disk artifacts (design.json & measure/*/report.json):
  - PENDING             not fetched yet
  - UNMEASURED          fetched, but measure.py has not run on it yet
  - RESTORED            latest measure.py report concluded RESTORED
  - RESTORED_WITH_GAPS  latest measure.py report concluded RESTORED_WITH_GAPS
  - NOT_RESTORED        latest measure.py report concluded NOT_RESTORED
  - DESIGN_MISSING      PRD item has no matching Figma frame (recorded as =MISSING)
  - SKIPPED             explicitly skipped with a user-confirmed reason

Usage:
  python scripts/tasks.py set --url "https://www.figma.com/design/<fileKey>/App" \\
      "公共壳层=10:1@src/layouts" \\
      "商品列表页=10:2@src/pages/list^T1" \\
      "商品筛选抽屉=10:3@src/pages/list/FilterDrawer.tsx^T2" \\
      "订单中心页=10:4@src/pages/orders^T1" \\
      "网络异常空状态=MISSING"
  python scripts/tasks.py prefetch [--workers 4]
  python scripts/tasks.py add "取消弹窗=10:5@src/pages/orders/CancelModal.tsx^T4"
  python scripts/tasks.py skip T3 --reason "用户确认二期实现"
  python scripts/tasks.py summary [--json]
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import figma_fetch  # noqa: E402
from lib.common import (SkillError, design_dir_name, get_token, normalize_node_id, now, parse_figma_url,  # noqa: E402
                        project_root, read_json, run_main, safe_path, work_dir, write_json)
from lib.figma_api import FigmaClient  # noqa: E402

MISSING_TOKENS = {"missing", "none", "-", "n/a", ""}
PREFIX_RE = re.compile(r"^T\d+\s*[:：\-]?\s*", re.I)
MODIFIER_TAIL_RE = re.compile(r"(?:@([^@^]+)|\^([^@^]+))\s*$")
SKIP_WALK_DIRS = {"node_modules", ".git", ".design-to-code", "__pycache__", "dist", "build"}


def _ledger_path(root: Path) -> Path:
    return safe_path(Path(work_dir(root)) / "tasks.json", root)


def _default_file_key(url: Optional[str], file_key: Optional[str], existing: Optional[dict]) -> Optional[str]:
    if file_key:
        return file_key.strip()
    if url:
        key, _ = parse_figma_url(url)
        return key
    return (existing or {}).get("defaultFileKey")


def _norm_scope_path(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.strip("/")


def _split_target_modifiers(raw_target: str) -> Tuple[str, List[str], List[str]]:
    """Peel trailing @scope1,scope2 and ^T1,T2 modifiers off a target string in any order."""
    rest = raw_target.strip()
    scopes: List[str] = []
    deps: List[str] = []
    while True:
        m = MODIFIER_TAIL_RE.search(rest)
        if not m:
            break
        scope_part, dep_part = m.group(1), m.group(2)
        if scope_part is not None:
            parsed = [_norm_scope_path(p) for p in scope_part.split(",") if _norm_scope_path(p)]
            scopes = parsed + scopes
        if dep_part is not None:
            parsed_d = [d.strip().upper() for d in dep_part.split(",") if d.strip()]
            deps = parsed_d + deps
        rest = rest[:m.start()].strip()

    dedup_scopes: List[str] = []
    for s in scopes:
        if s not in dedup_scopes:
            dedup_scopes.append(s)
    dedup_deps: List[str] = []
    for d in deps:
        if d not in dedup_deps:
            dedup_deps.append(d)
    return rest, dedup_scopes, dedup_deps


def _parse_item(spec: str, default_key: Optional[str], next_num: int) -> Dict[str, Any]:
    if "=" not in spec:
        raise SkillError("ARGUMENT_INVALID", f"task item must look like '标题=nodeId' or '标题=MISSING', got {spec!r}")
    raw_title, raw_rhs = spec.split("=", 1)
    title = PREFIX_RE.sub("", raw_title.strip()).strip() or f"Task {next_num}"
    target, scopes, deps = _split_target_modifiers(raw_rhs)
    tid = f"T{next_num}"
    extra: Dict[str, Any] = {}
    if scopes:
        extra["scope"] = scopes
    if deps:
        extra["dependsOn"] = deps

    if target.lower() in MISSING_TOKENS:
        return {"id": tid, "title": title, "fileKey": default_key, "nodeId": None, "designMissing": True, **extra}
    if "figma.com/" in target:
        fk, nid = parse_figma_url(target)
        if not nid:
            raise SkillError("ARGUMENT_INVALID", f"task URL must include node-id (or use =MISSING): {target}")
        return {"id": tid, "title": title, "fileKey": fk, "nodeId": nid, "designMissing": False, **extra}
    if not default_key:
        raise SkillError("FIGMA_TARGET_MISSING",
                         f"pass --url or --file-key (or a full Figma link on '{title}=...') so the fileKey is known")
    return {"id": tid, "title": title, "fileKey": default_key, "nodeId": normalize_node_id(target),
            "designMissing": False, **extra}


def _scopes_conflict(scope_a: List[str], scope_b: List[str]) -> bool:
    """Two tasks may run in parallel ONLY when both declare explicit @scope paths and no pair overlaps."""
    if not scope_a or not scope_b:
        return True
    for pa in scope_a:
        for pb in scope_b:
            if pa == pb or pa.startswith(pb + "/") or pb.startswith(pa + "/"):
                return True
    return False


def compute_waves(tasks_list: List[Dict[str, Any]]) -> Tuple[List[List[str]], List[str]]:
    """Topological + path-disjoint wave planner. Degrades cycles to sequential waves without raising."""
    warnings: List[str] = []
    all_ids = {t["id"] for t in tasks_list if t.get("id")}
    active = [
        t for t in tasks_list
        if not t.get("skipped") and not t.get("designMissing")
        and t.get("nodeId") and t.get("fileKey")
    ]
    active_ids = {t["id"] for t in active}
    deps_map: Dict[str, set] = {}
    for t in active:
        tid = t["id"]
        valid_deps = set()
        for dep in t.get("dependsOn") or []:
            dep_u = str(dep).strip().upper()
            if not dep_u:
                continue
            if dep_u == tid:
                warnings.append(f"{tid} depends on itself; self-dependency ignored")
                continue
            if dep_u not in all_ids:
                warnings.append(f"{tid} references unknown dependency {dep_u}; ignored")
                continue
            if dep_u in active_ids:
                valid_deps.add(dep_u)
        deps_map[tid] = valid_deps

    waves: List[List[str]] = []
    placed: set = set()
    remaining = list(active)
    while remaining:
        ready = [t for t in remaining if deps_map[t["id"]] <= placed]
        if not ready:
            cycle_str = ", ".join(t["id"] for t in remaining)
            warnings.append(f"dependency cycle detected involving [{cycle_str}]; degraded to sequential waves")
            chosen = [remaining[0]]
        else:
            chosen = []
            for cand in ready:
                if not chosen:
                    chosen.append(cand)
                elif all(not _scopes_conflict(cand.get("scope") or [], prev.get("scope") or []) for prev in chosen):
                    chosen.append(cand)
        wave_ids = [t["id"] for t in chosen]
        waves.append(wave_ids)
        placed.update(wave_ids)
        remaining = [t for t in remaining if t["id"] not in placed]
    return waves, warnings


def _is_scope_stale(root: Path, scopes: List[str], report_file: Path) -> bool:
    if not scopes or not report_file.is_file():
        return False
    try:
        rep_mtime = report_file.stat().st_mtime
    except OSError:
        return False
    for rel in scopes:
        target = root / rel
        if not target.exists():
            continue
        if target.is_file():
            try:
                if target.stat().st_mtime > rep_mtime + 2.0:
                    return True
            except OSError:
                pass
        elif target.is_dir():
            for cur, dirs, files in os.walk(target):
                dirs[:] = [d for d in dirs if d not in SKIP_WALK_DIRS and not d.startswith(".")]
                for fname in files:
                    try:
                        if (Path(cur) / fname).stat().st_mtime > rep_mtime + 2.0:
                            return True
                    except OSError:
                        continue
    return False


def _derive_task_state(root: Path, item: Dict[str, Any], wave_num: Optional[int] = None) -> Dict[str, Any]:
    out = dict(item)
    if wave_num is not None:
        out["wave"] = wave_num
    if item.get("skipped"):
        out["state"] = "SKIPPED"
        return out
    if item.get("designMissing") or not item.get("nodeId") or not item.get("fileKey"):
        out["state"] = "DESIGN_MISSING"
        return out
    ddir = root / ".design-to-code" / design_dir_name(item["fileKey"], item["nodeId"])
    if not (ddir / "design.json").exists():
        out["state"] = "PENDING"
        return out
    reports = sorted((ddir / "measure").glob("*/report.json")) if (ddir / "measure").exists() else []
    if not reports:
        out["state"] = "UNMEASURED"
        out["designDir"] = str(ddir.relative_to(root))
        return out
    latest_path = reports[-1]
    latest = read_json(latest_path)
    visual = latest.get("visual") or {}
    stale = _is_scope_stale(root, item.get("scope") or [], latest_path)
    out.update({
        "state": latest.get("conclusion") or "NOT_RESTORED",
        "rounds": len(reports),
        "fidelity": visual.get("fidelity"),
        "changedPixelRatio": visual.get("changedPixelRatio"),
        "report": str(latest_path.relative_to(root)),
        "diff": (latest.get("files") or {}).get("diff"),
        **({"stale": True} if stale else {}),
    })
    return out


def _render_summary(summary: Dict[str, Any]) -> str:
    lines = ["| ID | 波次 | 任务 | 节点 | 依赖 / 目录边界 | 状态 | 还原度 / 变化像素 | 轮次 | 备注 |",
             "|---|---:|---|---|---|---|---|---:|---|"]
    for t in summary["tasks"]:
        w_str = f"W{t['wave']}" if t.get("wave") else "—"
        node = f"`{t['nodeId']}`" if t.get("nodeId") else "—"
        meta_parts = []
        if t.get("dependsOn"):
            meta_parts.append("after " + ",".join(t["dependsOn"]))
        if t.get("scope"):
            meta_parts.append("`" + ",".join(t["scope"]) + "`")
        dep_scope = " · ".join(meta_parts) or "—"
        if t.get("fidelity") is not None and t.get("changedPixelRatio") is not None:
            metrics = f"{t['fidelity']:.3f} / {t['changedPixelRatio']:.3f}"
        else:
            metrics = "—"
        rounds = str(t["rounds"]) if t.get("rounds") else "—"
        note = t.get("skipReason") or (
            "设计稿缺失" if t["state"] == "DESIGN_MISSING" else
            "待运行 figma_fetch / prefetch" if t["state"] == "PENDING" else
            "待运行 measure.py" if t["state"] == "UNMEASURED" else
            "测量后源码有改动，建议重测" if t.get("stale") else
            ""
        )
        lines.append(
            f"| {t['id']} | {w_str} | {t['title']} | {node} | {dep_scope} | **{t['state']}** | {metrics} | {rounds} | {note} |"
        )
    c = summary["counts"]
    lines.append("")
    lines.append(f"汇总：共 {c['total']} 项 — RESTORED {c['restored']} / "
                 f"WITH_GAPS {c['gaps']} / NOT_RESTORED {c['notRestored']} / "
                 f"待完成(PENDING+UNMEASURED) {c['incomplete']} / 缺设计或跳过 {c['skippedOrMissing']}")
    if summary.get("waves"):
        w_desc = " -> ".join(
            f"Wave {idx + 1} [{', '.join(w)}{' (可并行)' if len(w) >= 2 else ''}]"
            for idx, w in enumerate(summary["waves"])
        )
        lines.append(f"波次计划：{w_desc}")
    if summary.get("readyWave"):
        rw = summary["readyWave"]
        mode = "目录无重叠，可并行派发 Subagent" if rw["parallelizable"] else "单任务串行执行"
        lines.append(f"当前可执行波次（Wave {rw['wave']}）：{', '.join(rw['tasks'])}（{mode}）")
    elif summary.get("nextTask"):
        lines.append(f"下一步待执行：{summary['nextTask']}")
    for warn in summary.get("warnings") or []:
        lines.append(f"提示：{warn}")
    return "\n".join(lines)


def _run_prefetch(root: Path, existing: Optional[dict], args, client=None) -> int:
    if not existing or not existing.get("tasks"):
        print(json.dumps({"status": "OK", "prefetched": 0, "failed": [], "note": "No tasks.json recorded."},
                         ensure_ascii=False))
        return 0
    by_fk: Dict[str, List[Dict[str, Any]]] = {}
    for t in existing["tasks"]:
        if t.get("skipped") or t.get("designMissing") or not t.get("fileKey") or not t.get("nodeId"):
            continue
        ddir = root / ".design-to-code" / design_dir_name(t["fileKey"], t["nodeId"])
        need_design = args.refresh or not (ddir / "design.json").is_file()
        need_ref = (not args.no_reference) and (args.refresh or not (ddir / "reference.png").is_file())
        if need_design or need_ref:
            by_fk.setdefault(t["fileKey"], []).append(t)

    if not by_fk:
        print(json.dumps({"status": "OK", "prefetched": 0, "failed": [], "note": "All tasks already fetched."},
                         ensure_ascii=False))
        return 0

    client = client or FigmaClient(get_token(), cache_dir=work_dir(root) / "cache", refresh=args.refresh)
    prefetched: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    workers = max(1, int(args.workers or 4))

    for fk, group in by_fk.items():
        unique_ids: List[str] = []
        for t in group:
            if t["nodeId"] not in unique_ids:
                unique_ids.append(t["nodeId"])
        try:
            payload = client.nodes(fk, unique_ids)
        except SkillError as err:
            for t in group:
                failed.append({"id": t["id"], "nodeId": t["nodeId"], "code": err.code, "message": err.message})
            continue

        nodes_map = payload.get("nodes") or {}
        render_targets: List[str] = []
        compiled_dirs: Dict[str, Tuple[Path, dict]] = {}
        for nid in unique_ids:
            try:
                out_dir, desc = figma_fetch.compile_node_bundle(root, fk, nid, nodes_map.get(nid), payload)
                compiled_dirs[nid] = (out_dir, desc)
                if not args.no_reference:
                    render_targets.append(nid)
            except SkillError as err:
                for t in group:
                    if t["nodeId"] == nid:
                        failed.append({"id": t["id"], "nodeId": nid, "code": err.code, "message": err.message})

        img_urls: Dict[str, Optional[str]] = {}
        if render_targets:
            try:
                img_urls = client.images(fk, render_targets, fmt="png", scale=figma_fetch.REFERENCE_SCALE)
            except SkillError as err:
                for nid in render_targets:
                    for t in group:
                        if t["nodeId"] == nid:
                            failed.append({"id": t["id"], "nodeId": nid, "code": err.code, "message": err.message})
                render_targets = []

        def _download_one(nid: str):
            out_dir, _ = compiled_dirs[nid]
            url = img_urls.get(nid)
            if url:
                client.download(url, out_dir / "reference.png")
                return nid
            figma_fetch.fetch_reference_with_fallback(client, fk, nid, out_dir, preferred_scale=1)
            return nid

        dl_failed: set = set()
        if render_targets:
            with ThreadPoolExecutor(max_workers=min(workers, len(render_targets))) as pool:
                futs = {pool.submit(_download_one, nid): nid for nid in render_targets}
                for fut in as_completed(futs):
                    nid = futs[fut]
                    try:
                        fut.result()
                    except SkillError as err:
                        dl_failed.add(nid)
                        for t in group:
                            if t["nodeId"] == nid:
                                failed.append({"id": t["id"], "nodeId": nid, "code": err.code, "message": err.message})

        for t in group:
            nid = t["nodeId"]
            if nid in compiled_dirs and nid not in dl_failed:
                out_dir, desc = compiled_dirs[nid]
                prefetched.append({
                    "id": t["id"], "nodeId": nid, "designDir": str(out_dir.relative_to(root)),
                    "nodes": desc.get("nodes"), "reference": (out_dir / "reference.png").is_file(),
                })

    print(json.dumps({
        "status": "OK" if not failed else "PARTIAL",
        "prefetched": len(prefetched),
        "tasks": prefetched,
        "failed": failed,
        "figmaRequests": getattr(client, "requests", 0),
        "cacheHits": getattr(client, "cache_hits", 0),
        **({"layeredFallbacks": client.layered_fallbacks} if getattr(client, "layered_fallbacks", 0) else {}),
    }, ensure_ascii=False, indent=2))
    return 0


def parse_args(argv=None):
    """Parse CLI subcommands and options for the multi-task ledger and wave planner."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0].startswith("-"):
        argv = ["summary", *argv]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd")

    p_set = sub.add_parser("set", help="record or replace the split task list")
    p_set.add_argument("--url", help="Figma file or section URL (provides default fileKey)")
    p_set.add_argument("--file-key", help="default Figma fileKey")
    p_set.add_argument("--project", help="project root")
    p_set.add_argument("items", nargs="+", help="'标题=nodeId[@scope][^T1]', '标题=FigmaURL', or '标题=MISSING'")

    p_add = sub.add_parser("add", help="append tasks to the existing list")
    p_add.add_argument("--url", help="Figma URL for default fileKey")
    p_add.add_argument("--file-key", help="default Figma fileKey")
    p_add.add_argument("--project", help="project root")
    p_add.add_argument("items", nargs="+", help="'标题=nodeId[@scope][^T1]' or '标题=MISSING'")

    p_skip = sub.add_parser("skip", help="mark a task as skipped with a user-confirmed reason")
    p_skip.add_argument("task_id", help="e.g. T2")
    p_skip.add_argument("--reason", required=True, help="why this task is skipped")
    p_skip.add_argument("--project", help="project root")

    p_pre = sub.add_parser("prefetch", help="batch-fetch & compile all pending task designs in parallel")
    p_pre.add_argument("--project", help="project root")
    p_pre.add_argument("--workers", type=int, default=4, help="parallel reference download workers (default: 4)")
    p_pre.add_argument("--no-reference", action="store_true", help="skip rendering 2x reference.png")
    p_pre.add_argument("--refresh", action="store_true", help="ignore cached responses and re-fetch all active tasks")

    p_sum = sub.add_parser("summary", help="derive live status and parallel waves from disk reports (always exits 0)")
    p_sum.add_argument("--project", help="project root")
    p_sum.add_argument("--json", action="store_true", help="print JSON instead of Markdown table")
    return parser.parse_args(argv)


def main(argv=None, client=None) -> int:
    """CLI entry point for setting, prefetching, skipping, and summarizing restoration tasks."""
    args = parse_args(argv)
    root = project_root(getattr(args, "project", None))
    path = _ledger_path(root)
    existing = read_json(path) if path.exists() else None

    if args.cmd == "set":
        key = _default_file_key(args.url, args.file_key, existing)
        items = [_parse_item(spec, key, idx + 1) for idx, spec in enumerate(args.items)]
        key = key or next((i["fileKey"] for i in items if i.get("fileKey")), None)
        waves, warnings = compute_waves(items)
        ledger = {"updatedAt": now(), "defaultFileKey": key, "tasks": items}
        write_json(path, ledger)
        print(json.dumps({
            "status": "OK", "tasks": len(items), "waves": waves,
            **({"warnings": warnings} if warnings else {}),
            "ledger": ".design-to-code/tasks.json",
        }, ensure_ascii=False))
        return 0

    if args.cmd == "add":
        tasks_list: List[Dict[str, Any]] = list((existing or {}).get("tasks") or [])
        key = _default_file_key(args.url, args.file_key, existing)
        start = len(tasks_list) + 1
        for offset, spec in enumerate(args.items):
            tasks_list.append(_parse_item(spec, key, start + offset))
        waves, warnings = compute_waves(tasks_list)
        ledger = {"updatedAt": now(), "defaultFileKey": key, "tasks": tasks_list}
        write_json(path, ledger)
        print(json.dumps({
            "status": "OK", "tasks": len(tasks_list), "waves": waves,
            **({"warnings": warnings} if warnings else {}),
            "ledger": ".design-to-code/tasks.json",
        }, ensure_ascii=False))
        return 0

    if args.cmd == "skip":
        if not existing:
            print(json.dumps({"status": "OK", "note": "No tasks.json recorded yet."}, ensure_ascii=False))
            return 0
        wanted = args.task_id.strip().upper()
        for t in existing.get("tasks") or []:
            if t.get("id", "").upper() == wanted:
                t["skipped"] = True
                t["skipReason"] = args.reason.strip()
        existing["updatedAt"] = now()
        write_json(path, existing)
        print(json.dumps({"status": "OK", "skipped": wanted, "reason": args.reason.strip()}, ensure_ascii=False))
        return 0

    if args.cmd == "prefetch":
        return _run_prefetch(root, existing, args, client=client)

    # summary (default): purely read-only, always exits 0
    if not existing or not existing.get("tasks"):
        msg = {"status": "OK", "tasks": [], "note": "No tasks.json recorded (single-node tasks do not need one)."}
        print(json.dumps(msg, ensure_ascii=False, indent=2) if args.json else msg["note"])
        return 0

    waves, warnings = compute_waves(existing["tasks"])
    wave_of: Dict[str, int] = {}
    for w_idx, w_ids in enumerate(waves, 1):
        for tid in w_ids:
            wave_of[tid] = w_idx

    enriched = [_derive_task_state(root, t, wave_of.get(t.get("id"))) for t in existing["tasks"]]
    by_id = {t["id"]: t for t in enriched}

    ready_wave = None
    for w_idx, w_ids in enumerate(waves, 1):
        pending_in_wave = [tid for tid in w_ids if by_id[tid]["state"] in ("PENDING", "UNMEASURED")]
        if pending_in_wave:
            ready_wave = {
                "wave": w_idx,
                "tasks": pending_in_wave,
                "parallelizable": len(pending_in_wave) >= 2,
            }
            break

    next_task = (ready_wave["tasks"][0] if ready_wave
                 else next((t["id"] for t in enriched if t["state"] in ("PENDING", "UNMEASURED")), None))
    counts = {
        "total": len(enriched),
        "restored": sum(1 for t in enriched if t["state"] == "RESTORED"),
        "gaps": sum(1 for t in enriched if t["state"] == "RESTORED_WITH_GAPS"),
        "notRestored": sum(1 for t in enriched if t["state"] == "NOT_RESTORED"),
        "incomplete": sum(1 for t in enriched if t["state"] in ("PENDING", "UNMEASURED")),
        "skippedOrMissing": sum(1 for t in enriched if t["state"] in ("SKIPPED", "DESIGN_MISSING")),
    }
    summary = {
        "status": "OK",
        "defaultFileKey": existing.get("defaultFileKey"),
        "counts": counts,
        "waves": waves,
        "readyWave": ready_wave,
        "nextTask": next_task,
        **({"warnings": warnings} if warnings else {}),
        "tasks": enriched,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2) if args.json else _render_summary(summary))
    return 0


if __name__ == "__main__":
    run_main(main)
