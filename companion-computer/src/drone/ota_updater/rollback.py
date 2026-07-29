"""Module: drone.ota_updater.rollback

Purpose: Automatic rollback to the previous software version if 3 consecutive
boot attempts fail. Tracks boot state via a persistent counter file.

Safety:
    - Rollback is automatic — no operator intervention required.
    - After rollback, the update is NOT retried without manual intervention.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import structlog

log = structlog.get_logger(__name__)

MAX_FAILED_BOOTS = 3
BOOT_COUNTER_FILE = Path("/app/ota/boot_counter.json")
VERSIONS_DIR = Path("/app/ota/versions")


class RollbackManager:
    """Tracks boot success/failure and triggers rollback when needed.

    Call ``record_boot_start()`` early in startup, then ``record_boot_success()``
    once the system is fully operational. If 3 consecutive boots fail
    (success never called), rollback is triggered on next boot.

    Example:
        ```python
        rb = RollbackManager()
        rb.record_boot_start()
        # ... initialize all modules ...
        rb.record_boot_success()  # Mark this boot as successful
        ```
    """

    def __init__(
        self,
        counter_file: Path = BOOT_COUNTER_FILE,
        versions_dir: Path = VERSIONS_DIR,
    ) -> None:
        self._counter_file = counter_file
        self._versions_dir = versions_dir
        self._counter_file.parent.mkdir(parents=True, exist_ok=True)

    def record_boot_start(self) -> None:
        """Increment the failed boot counter. Call at process start."""
        state = self._load_state()
        state["failed_boots"] += 1
        state["last_boot_start"] = time.time()
        state["boot_success"] = False
        self._save_state(state)

        if state["failed_boots"] >= MAX_FAILED_BOOTS:
            log.critical(
                "consecutive_boot_failures_triggering_rollback",
                count=state["failed_boots"],
                current_version=state.get("current_version"),
            )
            self._perform_rollback(state)

    def record_boot_success(self) -> None:
        """Mark the current boot as successful. Call when all modules are up."""
        state = self._load_state()
        state["failed_boots"] = 0
        state["boot_success"] = True
        state["last_success_time"] = time.time()
        self._save_state(state)
        log.info("boot_success_recorded", version=state.get("current_version"))

    def set_version(self, version: str) -> None:
        """Record the current software version."""
        state = self._load_state()
        state["previous_version"] = state.get("current_version")
        state["current_version"] = version
        self._save_state(state)

    def _perform_rollback(self, state: dict) -> None:
        previous = state.get("previous_version")
        if previous is None:
            log.critical("no_previous_version_available_cannot_rollback")
            return

        prev_dir = self._versions_dir / previous
        if not prev_dir.exists():
            log.critical("previous_version_not_found_on_disk", version=previous, dir=str(prev_dir))
            return

        # Atomically swap: current → .failed, previous → current
        current_dir = self._versions_dir / "current"
        failed_dir = self._versions_dir / "failed"

        if current_dir.exists():
            current_dir.rename(failed_dir)

        import shutil
        shutil.copytree(str(prev_dir), str(current_dir))

        state["failed_boots"] = 0
        state["current_version"] = previous
        state["previous_version"] = None
        self._save_state(state)

        log.critical("rollback_complete", rolled_back_to=previous)

    def _load_state(self) -> dict:
        if self._counter_file.exists():
            try:
                return json.loads(self._counter_file.read_text())
            except Exception:
                pass
        return {"failed_boots": 0, "boot_success": False, "current_version": None, "previous_version": None}

    def _save_state(self, state: dict) -> None:
        self._counter_file.write_text(json.dumps(state, indent=2))
