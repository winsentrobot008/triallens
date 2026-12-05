"""Standalone worker loop for ``TRIALLENS_QUEUE_MODE=worker``.

The web container only enqueues reports; this process claims queued rows and
runs the browser/LLM pipeline. Stage 1 assumes one worker per database.
"""

from __future__ import annotations

import logging
import signal
import time

from .config import get_settings, validate_production_settings
from .main import _remove_report_files, _sweep_work_dir, create_app

log = logging.getLogger("triallens.worker")

IDLE_POLL_SECONDS = 2.0


def _recover_running(store, storage) -> None:
    for report in store.list_active_reports():
        if report["status"] != "running":
            continue
        store.fail_report(report["id"], "INTERRUPTED", "The worker restarted before the report finished.")
        store.refund_trial(report["id"], "interrupted_refund")
        _remove_report_files(storage, report)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    if settings.queue_mode != "worker":
        raise SystemExit("TRIALLENS_QUEUE_MODE must be worker to run app.worker")
    validate_production_settings(settings)
    app = create_app(settings)
    store = app.state.store
    storage = app.state.storage
    process_report = app.state.process_report
    _sweep_work_dir(settings)
    _recover_running(store, storage)

    stopping = False

    def stop(signum, frame) -> None:
        nonlocal stopping
        stopping = True
        log.info(
            "shutdown requested; finishing the current job (container stop timeout should be >= %ss)",
            settings.shutdown_grace_seconds,
        )

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    while not stopping:
        try:
            report = store.claim_next_report()
        except Exception:
            log.exception("could not claim a queued report")
            time.sleep(IDLE_POLL_SECONDS)
            continue
        if report is None:
            time.sleep(IDLE_POLL_SECONDS)
            continue
        log.info("processing report %s", report["id"])
        process_report(report["id"])


if __name__ == "__main__":
    main()
