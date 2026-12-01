"""Bonus autoscaler: how many workers for a given queue length."""

import json

from scraper import autoscaler
from scraper.autoscaler import Decider, Policy, desired_workers

POLICY = Policy(min_workers=1, max_workers=6, tasks_per_worker=25, cooldown_s=60)


def test_desired_workers():
    assert desired_workers(0, POLICY) == 1          # never below the minimum
    assert desired_workers(25, POLICY) == 1
    assert desired_workers(26, POLICY) == 2
    assert desired_workers(100, POLICY) == 4
    assert desired_workers(5000, POLICY) == 6       # never above the maximum


def test_scale_up_at_once_scale_down_after_cooldown():
    d = Decider(POLICY)
    assert d.decide(load=120, current=1, now=0) == 5        # up immediately
    assert d.decide(load=10, current=5, now=10) == 5        # lower target: wait
    assert d.decide(load=10, current=5, now=50) == 5
    assert d.decide(load=10, current=5, now=71) == 1        # 61 s later: down
    assert d.decide(load=10, current=1, now=80) == 1


def test_a_burst_resets_the_cooldown():
    d = Decider(POLICY)
    d.decide(load=0, current=4, now=0)                      # lower target starts the clock
    assert d.decide(load=100, current=4, now=30) == 4       # load back: clock reset
    assert d.decide(load=0, current=4, now=70) == 4         # only 0 s of low load so far... (restarted)
    assert d.decide(load=0, current=4, now=131) == 1


def test_queue_load_reads_management_api(monkeypatch):
    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"messages_ready": 40, "messages_unacknowledged": 3}).encode()

    def fake_urlopen(request, timeout):
        seen["url"], seen["auth"] = request.full_url, request.get_header("Authorization")
        return Response()

    monkeypatch.setattr(autoscaler.urllib.request, "urlopen", fake_urlopen)
    assert autoscaler.queue_load("http://scraper:secret@rabbitmq:15672/api") == 43
    assert seen["url"] == "http://rabbitmq:15672/api/queues/%2F/crawl"
    assert seen["auth"].startswith("Basic ")
