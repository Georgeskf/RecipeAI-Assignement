"""Bonus (Task 3.3): scale worker containers automatically on queue length.

Runs in its own container (`docker compose --profile autoscale up -d`), which has the Docker CLI and
the Docker socket. Every AUTOSCALE_INTERVAL_S seconds:

    load    = jobs ready in the "crawl" queue + jobs being processed (unacknowledged)
    target  = ceil(load / AUTOSCALE_TASKS_PER_WORKER), kept between AUTOSCALE_MIN and AUTOSCALE_MAX
    scale up at once; scale down only after the target stayed lower for AUTOSCALE_COOLDOWN_S
    -> docker compose up -d --no-deps --no-recreate --no-build --scale worker=<target> worker

Scaling down is safe: Compose stops a worker with SIGTERM, Celery finishes the current job
(warm shutdown), and an unfinished job is acknowledged late, so RabbitMQ gives it to another worker.

Standard library only (the container is the small official docker:cli image + python3).
"""

from __future__ import annotations

import base64
import json
import logging
import math
import os
import subprocess
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

log = logging.getLogger("autoscaler")


@dataclass
class Policy:
    min_workers: int = 1
    max_workers: int = 6
    tasks_per_worker: int = 25
    cooldown_s: float = 60.0


def desired_workers(load: int, policy: Policy) -> int:
    """How many workers the current load needs."""
    wanted = math.ceil(load / policy.tasks_per_worker) if load > 0 else 0
    return max(policy.min_workers, min(policy.max_workers, wanted))


class Decider:
    """Scale up immediately; scale down only when the lower target has lasted `cooldown_s`."""

    def __init__(self, policy: Policy):
        self.policy = policy
        self._lower_since: float | None = None

    def decide(self, load: int, current: int, now: float) -> int:
        target = desired_workers(load, self.policy)
        if target > current:
            self._lower_since = None
            return target
        if target < current:
            if self._lower_since is None:
                self._lower_since = now
            if now - self._lower_since >= self.policy.cooldown_s:
                self._lower_since = None
                return target
            return current
        self._lower_since = None
        return current


def queue_load(api_url: str, queue: str = "crawl") -> int:
    """Ready + unacknowledged messages of the queue, from the RabbitMQ management API."""
    parts = urllib.parse.urlsplit(api_url)
    base = f"{parts.scheme}://{parts.hostname}:{parts.port or 15672}{parts.path.rstrip('/')}"
    request = urllib.request.Request(f"{base}/queues/%2F/{queue}")
    if parts.username:
        token = base64.b64encode(f"{parts.username}:{parts.password}".encode()).decode()
        request.add_header("Authorization", f"Basic {token}")
    with urllib.request.urlopen(request, timeout=10) as response:
        data = json.load(response)
    return int(data.get("messages_ready", 0)) + int(data.get("messages_unacknowledged", 0))


def compose(project: str, project_dir: str, *args: str) -> str:
    cmd = ["docker", "compose", "-p", project, "--project-directory", project_dir, *args]
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def running_workers(project: str) -> int:
    out = subprocess.run(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={project}",
                          "--filter", "label=com.docker.compose.service=worker"],
                         check=True, capture_output=True, text=True).stdout
    return len(out.split())


def own_project() -> str:
    """The Compose project this container belongs to (from its own labels)."""
    label = '{{ index .Config.Labels "com.docker.compose.project" }}'
    out = subprocess.run(["docker", "inspect", "-f", label, os.environ.get("HOSTNAME", "")],
                         capture_output=True, text=True)
    return out.stdout.strip() or os.environ.get("COMPOSE_PROJECT_NAME", "recipeai")


def main() -> None:
    logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    policy = Policy(int(os.environ.get("AUTOSCALE_MIN", "1")), int(os.environ.get("AUTOSCALE_MAX", "6")),
                    int(os.environ.get("AUTOSCALE_TASKS_PER_WORKER", "25")),
                    float(os.environ.get("AUTOSCALE_COOLDOWN_S", "60")))
    interval = float(os.environ.get("AUTOSCALE_INTERVAL_S", "10"))
    api_url = os.environ.get("RABBITMQ_API_URL", "http://scraper:scraper@rabbitmq:15672/api")
    project_dir = os.environ.get("PROJECT_DIR", "/project")
    project = own_project()
    decider = Decider(policy)
    log.info("autoscaling project %s: %s, every %.0fs", project, policy, interval)

    while True:
        try:
            load, current = queue_load(api_url), running_workers(project)
            target = decider.decide(load, current, time.monotonic())
            if target != current:
                log.info("queue load %d, %d workers -> scaling to %d", load, current, target)
                compose(project, project_dir, "up", "-d", "--no-deps", "--no-recreate", "--no-build",
                        "--scale", f"worker={target}", "worker")
            else:
                log.info("queue load %d, %d workers: ok", load, current)
        except Exception as exc:   # keep running: the next round may succeed
            log.warning("autoscaler round failed: %s", exc)
        time.sleep(interval)


if __name__ == "__main__":
    main()
