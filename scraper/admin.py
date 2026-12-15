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
    python -m scraper.admin graph extract [--site S] [--doc ID ...] [--limit N]
                                                   Phase 2: queue graph extraction of the chunks still to do
    python -m scraper.admin graph recheck [--site S] [--doc ID ...]
                                                   Phase 2: validate the done chunks again from the
                                                   model cache (after a rule change; no model call)
    python -m scraper.admin graph stats            Phase 2: extraction progress, nodes and edges per type
    python -m scraper.admin graph resolve [--type T ...] [--threshold X] [--dry-run]
                                                   Phase 2: merge the nodes that name one thing (rules, then
                                                   close names decided by the model)
    python -m scraper.admin graph links            Phase 2: LINKS_TO edges from the links table (no model)
    python -m scraper.admin graph merges [--sample N] [--method M]
                                                   Phase 2: the merges done (a random sample to check by hand)
    python -m scraper.admin graph node "utazi"     Phase 2: a node, its aliases and edges, with their pages
    python -m scraper.admin graph ask "Where does the grain in Canjeero come from?" [--site S]
                                                   Phase 2: a GraphRAG answer, with the facts it used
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


def rag_ask(question: str, site: str | None, k: int | None, timeout_s: float = 300, mode: str = "rag") -> int:
    from .api.routes.ask import publish, wait_for_answer
    from .rag.asks import AskStore
    from .settings import get_settings

    store = AskStore()
    s = get_settings()
    ask_id = store.create(question, mode=mode, site=site, k=k or s.ask_k,
                          rerank=s.ask_rerank and bool(s.rerank_model), username="admin-cli")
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


def graph_extract(site: str | None, docs: list[int] | None, limit: int | None) -> None:
    from .graph.extract import to_extract
    from .graph.store import GraphStore
    from .worker.ai_tasks import publish_extract_jobs

    todo = to_extract(GraphStore(), sites=[site] if site else None, document_ids=docs)
    ids = sorted(todo)[:limit] if limit else sorted(todo)
    publish_extract_jobs(ids)
    print(f"queued {len(ids)} documents ({sum(todo[i] for i in ids)} chunks) for graph extraction "
          f"(queue 'ai'); follow with: graph stats")


def graph_recheck(site: str | None, docs: list[int] | None) -> None:
    from .ai import get_chat_model
    from .ai.cache import ModelCache
    from .graph.extract import recheck_document
    from .graph.store import GraphStore

    store, cache, chat = GraphStore(), ModelCache(), get_chat_model()
    ids = sorted({c.document_id for c in store.chunks(sites=[site] if site else None, document_ids=docs)})
    stats_before = store.stats()
    chunks = edges = 0
    for i, doc in enumerate(ids, 1):
        result = recheck_document(doc, store=store, cache=cache, chat=chat)
        chunks, edges = chunks + result.chunks, edges + result.edges
        if i % 100 == 0:
            print(f"  {i}/{len(ids)} documents", flush=True)
    after = store.stats()
    print(f"rechecked {chunks} chunks of {len(ids)} documents from the cache: {edges} edges kept; "
          f"graph edges {sum(stats_before['edges'].values())} -> {sum(after['edges'].values())}, "
          f"nodes {sum(stats_before['nodes'].values())} -> {sum(after['nodes'].values())}")


def graph_resolve(types: list[str] | None, threshold: float, dry_run: bool) -> None:
    from .ai import get_chat_model, get_embedding_model
    from .ai.cache import ModelCache
    from .graph.resolve import Resolver
    from .graph.store import GraphStore

    store = GraphStore()
    before = len(store.nodes(types))
    resolver = Resolver(store, cache=ModelCache(), chat=get_chat_model(), embedder=get_embedding_model(),
                        threshold=threshold, dry_run=dry_run)
    result = resolver.run(types)
    if dry_run:
        for method, kept, merged in result.planned:
            if method != "model":
                print(f"  {method:<11} {merged!r} -> {kept!r}")
        for d in result.decisions:
            verdict = "MERGE" if d.same and d.words else "model" if d.same else "words" if d.words else "no"
            print(f"  {verdict:<5} {d.score:.3f} {d.type:<10} {d.a!r} / {d.b!r}: {d.reason}")
    merged = ", ".join(f"{m} {n}" for m, n in result.merged.items()) or "none"
    print(f"{'would merge' if dry_run else 'merged'}: {merged}; renamed {result.renamed}; "
          f"{result.edges_moved} edges moved; {result.embedded} names embedded; model asked about "
          f"{result.asked} pairs ({result.from_cache} from the cache)")
    if not dry_run:
        print(f"nodes (not recipes): {before} -> {len(store.nodes(types))}")


def graph_links() -> None:
    from .graph.links import build_links
    from .graph.store import GraphStore

    r = build_links(GraphStore())
    print(f"LINKS_TO from {r.pages} recipe pages: {r.edges} links ({r.to_recipe} to recipes, "
          f"{r.to_ingredient} to ingredient pages)")


def graph_ask(question: str, site: str | None, show: int) -> None:
    from .ai import get_chat_model, get_embedding_model, get_reranker
    from .ai.cache import ModelCache
    from .db.session import get_engine
    from .graph.answer import ask_graph
    from .settings import get_settings

    s = get_settings()
    answer, found = ask_graph(question, engine=get_engine(), cache=ModelCache(), chat=get_chat_model(),
                              embedder=get_embedding_model(), site=site, k=s.ask_k,
                              reranker=get_reranker(s) if s.ask_rerank else None,
                              candidates=s.rerank_candidates)
    print("recipes named:", ", ".join(r.name for r in found.recipes) or "-",
          "| mentioned:", ", ".join(m.name for m in found.mentioned) or "-",
          f"| {found.edges_walked} edges walked, {len(found.facts)} facts")
    for source in answer.sources[:show]:
        if source.get("kind") == "fact":
            print(f"  [{source['n']}] hop {source['hops']} {source['score']:5.2f}  {source['text']}")
        else:
            print(f"  [{source['n']}] passage  {' > '.join(source['heading_path'])}")
    print(f"\n{answer.answer}\n")
    for c in answer.citations:
        print(f"[{c.n}] {c.excerpt}\n    {c.url} (v{c.version})")
    print(f"\n{'refused' if answer.refused else 'answered'} in {answer.seconds:.1f} s"
          f"{' (from the cache)' if answer.cached else ''}, "
          f"{answer.input_tokens}+{answer.output_tokens} tokens")


def graph_merges(sample: int | None, method: str | None) -> None:
    from .graph.store import GraphStore

    for m in GraphStore().merges(sample=sample, method=method):
        score = f" {m['score']:.3f}" if m["score"] is not None else ""
        print(f"#{m['id']:<5} {m['type']:<10} {m['merged_name']!r} -> {m['kept_name']!r} "
              f"[{m['method']}{score}, {m['edges_moved']} edges] {m['reason']}")


def graph_stats() -> None:
    from .graph.extract import to_extract
    from .graph.store import GraphStore

    store = GraphStore()
    stats, todo = store.stats(), to_extract(store)
    print(f"{'site':<12} {'chunks':>7} {'bad JSON':>8} {'nodes':>7} {'edges':>7} {'dropped':>7} "
          f"{'s/chunk':>7} {'tokens in':>10} {'tokens out':>10}")
    for r in stats["sites"]:
        print(f"{r['site']:<12} {r['chunks']:>7} {r['bad_json']:>8} {r['nodes']:>7} {r['edges']:>7} "
              f"{r['rejected']:>7} {r['seconds'] / max(r['chunks'] - r['cached'], 1):>7.1f} "
              f"{r['input_tokens']:>10} {r['output_tokens']:>10}")
    print(f"still to do: {sum(todo.values())} chunks in {len(todo)} documents")
    print("nodes:", ", ".join(f"{t} {n}" for t, n in stats["nodes"].items()) or "-",
          f"(aliases {stats['aliases']})")
    print("edges:", ", ".join(f"{t} {n}" for t, n in stats["edges"].items()) or "-",
          f"(evidence rows {stats['evidence']})")
    if stats["merges"]:
        print(f"merged nodes: {sum(stats['merges'].values())} (",
              ", ".join(f"{m} {n}" for m, n in stats["merges"].items()), ")", sep="")
    if stats["reasons"]:
        print("most common reasons for a drop:")
        for why, n in stats["reasons"]:
            print(f"  {n:>6}  {why}")


def graph_node(name: str) -> int:
    from .graph.store import GraphStore

    nodes = GraphStore().find(name)
    for node in nodes:
        extra = f"  {node['properties']}" if node["properties"] else ""
        aliases = f"  aliases: {', '.join(node['aliases'])}" if node["aliases"] else ""
        print(f"{node['type']}: {node['name']}  (#{node['id']}, key {node['key']}){extra}{aliases}")
        for e in node["edges"]:
            arrow = f"-{e['type']}->" if e["out"] else f"<-{e['type']}-"
            props = f" {e['properties']}" if e["properties"] else ""
            print(f"  {arrow} {e['other']}{props}")
            for url in e["urls"][:2]:
                print(f"        {url}")
    if not nodes:
        print(f"no node named {name!r}")
    return 0 if nodes else 1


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
    graph = sub.add_parser("graph", help="Phase 2 knowledge graph").add_subparsers(dest="action",
                                                                                   required=True)
    extract = graph.add_parser("extract")
    extract.add_argument("--site")
    extract.add_argument("--doc", type=int, nargs="+", help="only these document ids")
    extract.add_argument("--limit", type=int, help="at most N documents")
    recheck = graph.add_parser("recheck")
    recheck.add_argument("--site")
    recheck.add_argument("--doc", type=int, nargs="+", help="only these document ids")
    graph.add_parser("stats")
    resolve = graph.add_parser("resolve")
    resolve.add_argument("--type", nargs="+", help="only these node types (Ingredient, Region, ...)")
    resolve.add_argument("--threshold", type=float, default=0.85, help="cosine of two names to ask the model")
    resolve.add_argument("--dry-run", action="store_true", help="show what would be merged, change nothing")
    graph.add_parser("links")
    gask = graph.add_parser("ask")
    gask.add_argument("question")
    gask.add_argument("--site")
    gask.add_argument("--show", type=int, default=15, help="sources to print (facts, then passages)")
    merges = graph.add_parser("merges")
    merges.add_argument("--sample", type=int, help="N random merges (for the check by hand)")
    merges.add_argument("--method", help="spelling | generic | region | preparation | model")
    graph.add_parser("node").add_argument("name")
    args = parser.parse_args(argv)

    if args.cmd == "graph":
        if args.action == "node":
            return graph_node(args.name)
        if args.action == "extract":
            graph_extract(args.site, args.doc, args.limit)
        elif args.action == "recheck":
            graph_recheck(args.site, args.doc)
        elif args.action == "resolve":
            graph_resolve(args.type, args.threshold, args.dry_run)
        elif args.action == "merges":
            graph_merges(args.sample, args.method)
        elif args.action == "links":
            graph_links()
        elif args.action == "ask":
            graph_ask(args.question, args.site, args.show)
        else:
            graph_stats()
        return 0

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
