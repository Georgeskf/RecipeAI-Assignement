"""Admin command line (Task 5 adds the same actions to the API and the web UI).

    python -m scraper.admin crawl start --site eatfresh [--incremental] [--max-pages N] [--wait]
    python -m scraper.admin crawl status CRAWL_ID
    python -m scraper.admin dlq list
    python -m scraper.admin dlq retry ID
    python -m scraper.admin workers
    python -m scraper.admin user add --username alice --role viewer     (asks for the password)
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
import time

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
    args = parser.parse_args(argv)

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
            print(f"#{d.id}  {d.attempts} attempts  {d.error_kind}/{d.http_status}  {d.url}")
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
