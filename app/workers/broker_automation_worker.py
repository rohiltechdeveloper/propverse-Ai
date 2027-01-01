"""Standalone CLI entrypoint for the Broker Automation outbox worker.

Run:
    python -m app.workers.broker_automation_worker
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys

from app.services.broker_worker import BrokerAutomationWorker, BrokerWorkerConfig

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PROPVERSE AI Broker Automation Worker")
    parser.add_argument("--once", action="store_true", help="Process one batch and exit.")
    parser.add_argument("--worker-id", type=str, default="", help="Optional stable worker ID.")
    parser.add_argument("--batch-size", type=int, default=10, help="Max events claimed per cycle.")
    args = parser.parse_args(argv)

    worker = BrokerAutomationWorker(
        config=BrokerWorkerConfig(
            worker_id=args.worker_id,
            batch_size=args.batch_size,
        )
    )

    def _handle_signal(signum: int, _frame: object) -> None:
        logger.info("Received signal %s; requesting graceful worker shutdown.", signum)
        worker.request_shutdown()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    if args.once:
        stats = worker.run_once()
        logger.info("Worker single cycle finished: %s", stats)
        return 0

    worker.run_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
