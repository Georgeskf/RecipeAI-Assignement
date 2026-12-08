"""Admin command line (Task 5 adds the same actions to the API and the web UI).

    python -m scraper.admin crawl start --site eatfresh [--incremental] [--max-pages N] [--wait]
    python -m scraper.admin crawl status CRAWL_ID
    python -m scraper.admin dlq list
    python -m scraper.admin dlq retry ID
    python -m scraper.admin workers
    python -m scraper.admin user add --username alice --role viewer     (asks for the password)
    python -m scraper.admin models check   Phase 2: Ollama, models and a job on an ai-worker all work
    python -m scraper.admin models usage   Phase 2: model calls, tokens, time and cost so far
    python -m scraper.admin rag chunk [--site S]   Phase 2: queue chunking of every current document
    python -m scraper.admin rag index [--site S]   Phase 2: queue chunking + embedding of what is missing
    python -m scraper.admin rag stats              Phase 2: chunks and vectors per site and scheme
    python -m scraper.admin rag search "question" [--site S] [--scheme windows] [--mode keyword|vector] [-k 5]
                                                   Phase 2: the best chunks (hybrid search, like the API)
    python -m scraper.admin rag ask "question" [--site S] [-k 6]
                                                   Phase 2: an answer with cited sources (ai-worker job)
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
import time
import uuid

from . import control
from .auth import ROLES, UserStore
from .jobs import CrawlStore


def _status(store: CrawlStore, crawl_id: str) -> dict:
    crawl = store.get_crawl(crawl_id)
    if crawl is None:
        raise SystemExit(f"unknown crawl {crawl_id}")
    end = crawl.finished_at.timestamp() if crawl.finished_at else time.time()
    seconds = end - crawl.created_at.timestamp()
    return {"crawl_id": crawl.id, "site": crawl.site_id, "mode": crawl.mode, "status": crawl.status,
            "seconds": round(seconds, 1), "urls": store.progress(crawl_id)}


def models_check(timeout_s: float = 300) -> int:
    """Check every link of the chain: settings, Ollama, installed models, queue, ai-worker, cache."""
    import redis

    from .ai import ModelError, get_embedding_model
    from .ai.factory import ollama_client
    from .settings import get_settings
    from .worker.ai_tasks import CHECK_RESULT_KEY, ai_check

    s = get_settings()
    print(f"provider {s.llm_provider} at {s.ollama_url}: chat {s.llm_model}, embeddings {s.embed_model} "
          f"({s.embed_dim} dims)")
    if s.llm_provider == "ollama":
        try:
            installed = ollama_client(s.ollama_url, s.llm_timeout_s).models()
        except ModelError as exc:
            print(f"FAIL  {exc}")
            print("      Is Ollama running on this computer? (menu bar icon, or `ollama serve`)")
            return 1
        print(f"ok    Ollama reachable, {len(installed)} models installed")
        names = set(installed) | {n.removesuffix(":latest") for n in installed}
        for model in (s.llm_model, s.embed_model):
            if model not in names:
                print(f"FAIL  model {model} is not installed: run `ollama pull {model}` on the host")
                return 1
        print("ok    both models installed")
        try:
            got = len(get_embedding_model(s).embed(["test"]).vectors[0])
        except ModelError as exc:
            print(f"FAIL  {exc}")
            return 1
        print(f"ok    {s.embed_model} returns {got}-dimensional vectors")

    check_id = uuid.uuid4().hex[:12]
    ai_check.apply_async(args=[check_id])
    print(f"...   job {check_id} sent to queue '{s.ai_queue}', waiting for an ai-worker", flush=True)
    r, deadline = redis.Redis.from_url(s.redis_url), time.time() + timeout_s
    while time.time() < deadline:
        raw = r.get(CHECK_RESULT_KEY.format(check_id))
        if raw:
            result = json.loads(raw)
            if "error" in result:
                print(f"FAIL  the ai-worker got: {result['error']}")
                return 1
            source = "from the cache" if result["cached"] else "model called"
            print(f"ok    ran on {result['worker']} in {result['seconds']} s ({source}): "
                  f"{json.dumps(result['answer'])}")
            return 0
        time.sleep(1)
    print("FAIL  no answer: is an ai-worker running? (docker compose ps ai-worker)")
    return 1


def models_usage() -> None:
    from .ai.cache import ModelCache

    rows = ModelCache().usage()
    print(f"{'kind':<6} {'model':<24} {'calls':>7} {'tokens in':>10} {'tokens out':>10} "
          f"{'seconds':>9} {'cost $':>8}")
    for u in rows:
        print(f"{u.kind:<6} {u.model:<24} {u.calls:>7} {u.input_tokens:>10} {u.output_tokens:>10} "
              f"{u.seconds:>9.1f} {u.cost_usd:>8.2f}")
    total = sum(u.cost_usd for u in rows)
    calls, seconds = sum(u.calls for u in rows), sum(u.seconds for u in rows)
    print(f"total cost: ${total:.2f} ({calls} calls, {seconds:.0f} s of model time)")


def rag_chunk(site: str | None) -> None:
    from .rag.store import ChunkStore
    from .worker.ai_tasks import publish_chunk_jobs

    ids = ChunkStore().to_chunk([site] if site else None)
    publish_chunk_jobs(ids)
    print(f"queued {len(ids)} documents for chunking (queue 'ai'); follow with: rag stats")


def rag_index(site: str | None) -> None:
    from .ai import get_embedding_model
    from .rag.store import ChunkStore
    from .settings import get_settings
    from .worker.ai_tasks import publish_index_jobs

    model = get_embedding_model(get_settings()).name
    ids = ChunkStore().to_index(model, [site] if site else None)
    publish_index_jobs(ids)
    print(f"queued {len(ids)} documents for chunking and embedding with {model} (queue 'ai'); "
          f"follow with: rag stats")


def rag_stats() -> None:
    from .rag.store import ChunkStore

    print(f"{'site':<12} {'scheme':<9} {'documents':>9} {'chunks':>7} {'embedded':>8} {'avg tokens':>10} "
          f"{'max tokens':>10}")
    for r in ChunkStore().stats():
        print(f"{r.site_id:<12} {r.scheme:<9} {r.documents:>9} {r.chunks:>7} {r.embedded:>8} "
              f"{r.avg_tokens:>10} {r.max_tokens:>10}")


def rag_search(question: str, site: str | None, scheme: str, mode: str, k: int) -> None:
    from .rag.hybrid import hybrid_search

    started = time.perf_counter()
    hits = hybrid_search(question, mode=mode, scheme=scheme, sites=[site] if site else None, k=k)
    print(f"{mode} search, {scheme}, {time.perf_counter() - started:.2f} s")
    for rank, h in enumerate(hits, 1):
        ranks = f"keyword #{h.keyword_rank or '-'}, vector #{h.vector_rank or '-'}"
        print(f"{rank}. {h.score:.4f} ({ranks})  {h.site_id}  {' > '.join(h.heading_path)}  (v{h.version})")
        print(f"   {h.url}")
        snippet = " ".join(h.text.split())
        print(f"   {snippet[:200]}{'...' if len(snippet) > 200 else ''}")
    if not hits:
        print("nothing found (for vector search, run rag index first)")


def rag_ask(question: str, site: str | None, k: int | None, timeout_s: float = 300) -> int:
    from .api.routes.ask import publish, wait_for_answer
    from .rag.asks import AskStore
    from .settings import get_settings

    store = AskStore()
    ask_id = store.create(question, site=site, k=k or get_settings().ask_k, username="admin-cli")
    publish(ask_id)
    print(f"question {ask_id} queued for an ai-worker...")
    wait_for_answer(ask_id, timeout_s)
    a = store.get(ask_id)
    if a.status != "done":
        print(f"not answered yet ({a.status}{': ' + a.error if a.error else ''}); "
              f"see GET /api/ask/{ask_id}")
        return 1
    print(f"\n{a.answer}\n")
    for c in a.citations:
        print(f"[{c['n']}] {' > '.join(c['heading_path'])} (v{c['version']})\n    {c['url']}")
    extra = f", {a.dropped_citations} citation(s) dropped" if a.dropped_citations else ""
    print(f"\n{'refused' if a.refused else 'answered'} in {a.seconds:.1f} s by {a.model}"
          f"{' (from the cache)' if a.cached else ''}, {a.input_tokens}+{a.output_tokens} tokens{extra}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scraper.admin")
    sub = parser.add_subparsers(dest="cmd", required=True)
    crawl = sub.add_parser("crawl").add_subparsers(dest="action", required=True)
    start = crawl.add_parser("start")
    start.add_argument("--site", required=True)
    start.add_argument("--incremental", action="store_true")
    start.add_argument("--max-pages", type=int)
    start.add_argument("--wait", action="store_true", help="wait until the crawl finished, print its summary")
    crawl.add_parser("status").add_argument("crawl_id")
    dlq = sub.add_parser("dlq").add_subparsers(dest="action", required=True)
    dlq.add_parser("list")
    dlq.add_parser("retry").add_argument("id", type=int)
    sub.add_parser("workers")
    user = sub.add_parser("user").add_subparsers(dest="action", required=True)
    add = user.add_parser("add", help="create an API account, or change its password and role")
    add.add_argument("--username", required=True)
    add.add_argument("--role", choices=ROLES, required=True)
    add.add_argument("--password", help="default: asked without showing it")
    models = sub.add_parser("models", help="Phase 2 models").add_subparsers(dest="action", required=True)
    models.add_parser("check")
    models.add_parser("usage")
    rag = sub.add_parser("rag", help="Phase 2 retrieval").add_subparsers(dest="action", required=True)
    rag.add_parser("chunk").add_argument("--site")
    rag.add_parser("index").add_argument("--site")
    rag.add_parser("stats")
    search = rag.add_parser("search")
    search.add_argument("question")
    search.add_argument("--site")
    search.add_argument("--scheme", default="sections", choices=["sections", "windows"])
    search.add_argument("--mode", default="hybrid", choices=["hybrid", "keyword", "vector"])
    search.add_argument("-k", type=int, default=5)
    ask = rag.add_parser("ask")
    ask.add_argument("question")
    ask.add_argument("--site")
    ask.add_argument("-k", type=int)
    args = parser.parse_args(argv)

    if args.cmd == "rag" and args.action == "ask":
        return rag_ask(args.question, args.site, args.k)
    if args.cmd == "rag":
        {"chunk": lambda: rag_chunk(args.site), "index": lambda: rag_index(args.site),
         "stats": rag_stats,
         "search": lambda: rag_search(args.question, args.site, args.scheme, args.mode, args.k),
         }[args.action]()
        return 0

    if args.cmd == "models":
        if args.action == "check":
            return models_check()
        models_usage()
        return 0

    if args.cmd == "user":
        UserStore().save(args.username, args.password or getpass.getpass("password: "), args.role)
        print(f"saved {args.username} ({args.role})")
        return 0

    store = CrawlStore()
    if args.cmd == "crawl" and args.action == "start":
        crawl_id = control.start_crawl(args.site, "incremental" if args.incremental else "full",
                                       args.max_pages, store)
        print(f"started crawl {crawl_id}", file=sys.stderr)
        if args.wait:
            while (store.get_crawl(crawl_id).status) == "running":
                time.sleep(1)
            print(json.dumps(_status(store, crawl_id)))
        else:
            print(crawl_id)
    elif args.cmd == "crawl" and args.action == "status":
        print(json.dumps(_status(store, args.crawl_id), indent=2))
    elif args.cmd == "dlq" and args.action == "list":
        for d in store.dead_letters():
            print(f"#{d.id}  [{d.job}]  {d.attempts} attempts  {d.error_kind}/{d.http_status}  {d.url}")
            print(f"      {d.last_error}")
    elif args.cmd == "dlq" and args.action == "retry":
        print("re-queued" if control.retry_dead_letter(args.id, store) else "not found or already retried")
    elif args.cmd == "workers":
        print(f"queue length: {control.queue_length()}")
        for w in control.active_workers():
            print(f"{w['hostname']}  jobs done: {w['jobs_done']}  now: {w['current_url'] or '-'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
