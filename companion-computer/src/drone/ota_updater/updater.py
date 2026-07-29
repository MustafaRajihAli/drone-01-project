"""Module: drone.ota_updater.updater

Purpose: Download signed update bundles from S3/HTTPS, verify signatures,
and perform atomic installation with automatic rollback on failure.

Safety:
    - NEVER install without signature verification.
    - Uses atomic directory swap for update (no partial states).
    - Rollback triggered automatically after 3 failed boots.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import asyncio
import shutil
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

import structlog

from drone.ota_updater.rollback import RollbackManager
from drone.ota_updater.signature_verify import SignatureVerifier

log = structlog.get_logger(__name__)


def _version_tuple(version: str) -> tuple[int, ...]:
    """Parse a dotted version into comparable integers, ignoring any suffix."""
    parts: list[int] = []
    for chunk in version.strip().split("."):
        digits = ""
        for character in chunk:
            if not character.isdigit():
                break
            digits += character
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def _assert_safe_members(tar: tarfile.TarFile, destination: Path) -> None:
    """Reject any archive member that would land outside `destination`.

    Raises:
        ValueError: on absolute paths, parent-directory escapes, or links
            pointing outside the extraction root.
    """
    root = destination.resolve()
    for member in tar.getmembers():
        target = (root / member.name).resolve()
        if not _is_within(target, root):
            raise ValueError(
                f"Refusing bundle: member '{member.name}' escapes the extraction directory"
            )
        if member.issym() or member.islnk():
            link_target = (target.parent / member.linkname).resolve()
            if not _is_within(link_target, root):
                raise ValueError(
                    f"Refusing bundle: link '{member.name}' points outside "
                    f"the extraction directory"
                )


def _is_within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _is_newer(remote: str, current: str) -> bool:
    """True if `remote` is a strictly newer version than `current`.

    String comparison is wrong here: "0.10.0" <= "0.9.0" lexicographically, so a
    plain `<=` check silently refuses every release after .9 — the update the
    fleet most needs is the one it would never install.
    """
    if not remote:
        return False
    return _version_tuple(remote) > _version_tuple(current)


@dataclass
class OTAConfig:
    update_url: str = ""           # HTTPS URL for update manifest
    versions_dir: str = "/app/ota/versions"
    check_interval_s: float = 3600.0   # Check for updates hourly
    current_version: str = "0.1.0"


class OTAUpdater:
    """Over-the-air updater with signature verification and atomic swap.

    Example:
        ```python
        updater = OTAUpdater(OTAConfig(update_url="https://updates.example.com"))
        await updater.start()
        ```
    """

    def __init__(
        self,
        config: OTAConfig,
        verifier: SignatureVerifier | None = None,
        rollback: RollbackManager | None = None,
    ) -> None:
        self._cfg = config
        self._verifier = verifier or SignatureVerifier()
        # Injectable so a test (or a dev box) is not forced to create
        # /app/ota on import; RollbackManager mkdir's its counter directory.
        self._rollback = rollback or RollbackManager()
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        """Start the periodic update check loop."""
        self._rollback.record_boot_start()
        # Boot success is recorded by the caller once all modules are up
        self._task = asyncio.create_task(self._update_loop())
        log.info("ota_updater_started", version=self._cfg.current_version)

    async def stop(self) -> None:
        """Stop the update loop."""
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def mark_boot_success(self) -> None:
        """Call once all modules are running — resets the rollback counter."""
        self._rollback.record_boot_success()

    async def check_and_apply(self) -> bool:
        """Check for a new update and apply it if available.

        Returns:
            True if an update was installed (reboot required), False otherwise.
        """
        if not self._cfg.update_url:
            log.debug("ota_no_update_url_configured")
            return False

        try:
            manifest = await self._fetch_manifest()
            if manifest is None:
                return False

            remote_version = manifest.get("version", "")
            if not _is_newer(remote_version, self._cfg.current_version):
                log.info("ota_up_to_date", current=self._cfg.current_version)
                return False

            log.info("ota_update_available", remote=remote_version, current=self._cfg.current_version)

            bundle_url = manifest["bundle_url"]
            sig_url = manifest["signature_url"]
            bundle_path, sig_path = await self._download_bundle(bundle_url, sig_url)

            self._verifier.verify_bundle(bundle_path, sig_path)
            await self._install_bundle(bundle_path, remote_version)

            self._rollback.set_version(remote_version)
            log.critical("ota_update_installed_reboot_required", version=remote_version)
            return True

        except Exception as e:
            log.error("ota_update_failed", error=str(e))
            return False

    async def _update_loop(self) -> None:
        while not self._stop.is_set():
            await self.check_and_apply()
            await asyncio.sleep(self._cfg.check_interval_s)

    async def _fetch_manifest(self) -> dict | None:
        try:
            import aiohttp
            async with aiohttp.ClientSession() as session:
                async with session.get(self._cfg.update_url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status == 200:
                        return await resp.json()
                    log.warning("ota_manifest_fetch_failed", status=resp.status)
                    return None
        except Exception as e:
            log.warning("ota_manifest_fetch_error", error=str(e))
            return None

    async def _download_bundle(self, bundle_url: str, sig_url: str) -> tuple[Path, Path]:
        import aiohttp
        tmp_dir = Path(tempfile.mkdtemp())

        async def _download(url: str, dest: Path) -> None:
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    resp.raise_for_status()
                    dest.write_bytes(await resp.read())

        bundle_path = tmp_dir / "update.tar.gz"
        sig_path = tmp_dir / "update.sig"
        await asyncio.gather(_download(bundle_url, bundle_path), _download(sig_url, sig_path))
        log.info("ota_bundle_downloaded", size=bundle_path.stat().st_size)
        return bundle_path, sig_path

    async def _install_bundle(self, bundle_path: Path, version: str) -> None:
        """Extract and atomically install the update bundle."""
        versions_dir = Path(self._cfg.versions_dir)
        versions_dir.mkdir(parents=True, exist_ok=True)
        staging_dir = versions_dir / f"{version}_staging"
        final_dir = versions_dir / version

        # Extract to staging. A plain extractall() lets a bundle containing
        # "../../etc/..." or an absolute path write anywhere the process can
        # reach ("tar slip"); the signature check is the first line of defence,
        # but extraction must not be exploitable on its own.
        staging_dir.mkdir(parents=True, exist_ok=True)
        with tarfile.open(bundle_path, "r:gz") as tar:
            _assert_safe_members(tar, staging_dir)
            try:
                tar.extractall(str(staging_dir), filter="data")  # Python >= 3.12
            except TypeError:
                tar.extractall(str(staging_dir))  # noqa: S202 — members validated above

        # Atomic rename
        staging_dir.rename(final_dir)

        # Swap "current" symlink
        current_link = versions_dir / "current"
        if current_link.is_symlink():
            current_link.unlink()
        current_link.symlink_to(final_dir)

        log.info("ota_bundle_installed", version=version, dir=str(final_dir))
