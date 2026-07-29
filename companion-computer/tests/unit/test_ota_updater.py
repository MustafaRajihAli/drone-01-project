"""Unit tests for the OTA updater: signature verification, rollback, install.

An OTA path is the most privileged code in the system — it replaces the software
that flies the aircraft. These tests pin the fail-closed behaviour: an update
that cannot be verified must be refused, not accepted with a warning.
"""

from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from drone.ota_updater.rollback import MAX_FAILED_BOOTS, RollbackManager
from drone.ota_updater.signature_verify import EMBEDDED_PUBLIC_KEY_HEX, SignatureVerifier
from drone.ota_updater.updater import (
    OTAConfig,
    OTAUpdater,
    _assert_safe_members,
    _is_newer,
    _version_tuple,
)

# CI selects unit tests by marker (pytest -m unit).
pytestmark = pytest.mark.unit


@pytest.fixture
def bundle(tmp_path: Path) -> tuple[Path, Path]:
    bundle_path = tmp_path / "update.tar.gz"
    signature_path = tmp_path / "update.sig"
    bundle_path.write_bytes(b"payload")
    signature_path.write_bytes(b"\x00" * 64)
    return bundle_path, signature_path


class TestSignatureVerifier:
    def test_placeholder_public_key_is_refused(self, bundle: tuple[Path, Path]) -> None:
        """Shipping with the all-zero placeholder key must be an explicit refusal,
        not a verification failure that looks like a bad signature."""
        bundle_path, signature_path = bundle

        with pytest.raises(ValueError, match="placeholder"):
            SignatureVerifier().verify_bundle(bundle_path, signature_path)

    def test_missing_cryptography_fails_closed(
        self, bundle: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Previously this logged a warning and returned, accepting ANY bundle on
        a machine without the cryptography package. It must refuse instead."""
        bundle_path, signature_path = bundle
        real_import = __builtins__["__import__"] if isinstance(__builtins__, dict) else __import__

        def _no_cryptography(name: str, *args: object, **kwargs: object) -> object:
            if name.startswith("cryptography"):
                raise ImportError("no cryptography")
            return real_import(name, *args, **kwargs)  # type: ignore[operator]

        monkeypatch.setattr("builtins.__import__", _no_cryptography)

        verifier = SignatureVerifier(public_key_hex="ab" * 32)
        with pytest.raises(ValueError, match="cannot be verified"):
            verifier.verify_bundle(bundle_path, signature_path)

    def test_bad_signature_is_rejected(self, bundle: tuple[Path, Path]) -> None:
        bundle_path, signature_path = bundle
        # A syntactically valid but wrong key/signature pair.
        verifier = SignatureVerifier(public_key_hex="ab" * 32)

        with pytest.raises(ValueError, match="FAILED|cannot be verified"):
            verifier.verify_bundle(bundle_path, signature_path)

    def test_valid_signature_is_accepted(self, tmp_path: Path) -> None:
        crypto = pytest.importorskip("cryptography")
        assert crypto  # keep the import referenced
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

        private_key = Ed25519PrivateKey.generate()
        public_hex = private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        payload = b"a real update bundle"
        bundle_path = tmp_path / "update.tar.gz"
        signature_path = tmp_path / "update.sig"
        bundle_path.write_bytes(payload)
        signature_path.write_bytes(private_key.sign(payload))

        # Should not raise.
        SignatureVerifier(public_key_hex=public_hex).verify_bundle(bundle_path, signature_path)

    def test_tampered_bundle_fails_a_previously_valid_signature(self, tmp_path: Path) -> None:
        pytest.importorskip("cryptography")
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

        private_key = Ed25519PrivateKey.generate()
        public_hex = private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        bundle_path = tmp_path / "update.tar.gz"
        signature_path = tmp_path / "update.sig"
        signature_path.write_bytes(private_key.sign(b"original"))
        bundle_path.write_bytes(b"tampered")

        with pytest.raises(ValueError, match="FAILED"):
            SignatureVerifier(public_key_hex=public_hex).verify_bundle(bundle_path, signature_path)

    def test_missing_files_raise_file_not_found(self, tmp_path: Path) -> None:
        verifier = SignatureVerifier(public_key_hex="ab" * 32)
        missing = tmp_path / "nope.tar.gz"
        signature = tmp_path / "s.sig"
        signature.write_bytes(b"x")

        with pytest.raises(FileNotFoundError, match="Bundle not found"):
            verifier.verify_bundle(missing, signature)

        bundle = tmp_path / "b.tar.gz"
        bundle.write_bytes(b"x")
        with pytest.raises(FileNotFoundError, match="Signature not found"):
            verifier.verify_bundle(bundle, tmp_path / "nope.sig")

    def test_sha256_matches_hashlib(self, tmp_path: Path) -> None:
        import hashlib

        path = tmp_path / "file.bin"
        path.write_bytes(b"contents")

        digest = SignatureVerifier(public_key_hex="ab" * 32).sha256_hex(path)

        assert digest == hashlib.sha256(b"contents").hexdigest()

    def test_placeholder_constant_is_still_all_zeros(self) -> None:
        """If someone provisions a real key by editing the constant, the
        placeholder guard must be removed with it — this test is the reminder."""
        assert set(EMBEDDED_PUBLIC_KEY_HEX) == {"0"}


class TestVersionComparison:
    @pytest.mark.parametrize(
        ("remote", "current", "expected"),
        [
            ("0.2.0", "0.1.0", True),
            ("0.1.0", "0.1.0", False),
            ("0.1.0", "0.2.0", False),
            # The bug this replaces: lexicographically "0.10.0" <= "0.9.0".
            ("0.10.0", "0.9.0", True),
            ("1.0.0", "0.99.99", True),
            ("2.0", "10.0", False),
            ("1.2.3-rc1", "1.2.2", True),
            ("", "0.1.0", False),
        ],
    )
    def test_is_newer(self, remote: str, current: str, expected: bool) -> None:
        assert _is_newer(remote, current) is expected

    def test_version_tuple_ignores_suffixes(self) -> None:
        assert _version_tuple("1.4.2-jetson") == (1, 4, 2)
        assert _version_tuple("3") == (3,)


class TestTarSlipProtection:
    @staticmethod
    def _archive_with(name: str, tmp_path: Path, linkname: str | None = None) -> tarfile.TarFile:
        archive_path = tmp_path / "evil.tar.gz"
        with tarfile.open(archive_path, "w:gz") as tar:
            info = tarfile.TarInfo(name=name)
            if linkname is not None:
                info.type = tarfile.SYMTYPE
                info.linkname = linkname
                tar.addfile(info)
            else:
                data = b"pwned"
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return tarfile.open(archive_path, "r:gz")

    def test_parent_directory_escape_is_refused(self, tmp_path: Path) -> None:
        destination = tmp_path / "staging"
        destination.mkdir()
        with (
            self._archive_with("../../etc/passwd", tmp_path) as tar,
            pytest.raises(ValueError, match="escapes the extraction directory"),
        ):
            _assert_safe_members(tar, destination)

    def test_symlink_pointing_outside_is_refused(self, tmp_path: Path) -> None:
        destination = tmp_path / "staging"
        destination.mkdir()
        with (
            self._archive_with("link", tmp_path, linkname="../../../etc/shadow") as tar,
            pytest.raises(ValueError, match="points outside"),
        ):
            _assert_safe_members(tar, destination)

    def test_ordinary_members_are_allowed(self, tmp_path: Path) -> None:
        destination = tmp_path / "staging"
        destination.mkdir()
        with self._archive_with("drone/core/types.py", tmp_path) as tar:
            _assert_safe_members(tar, destination)  # must not raise


class TestRollbackManager:
    @staticmethod
    def _manager(tmp_path: Path) -> RollbackManager:
        return RollbackManager(
            counter_file=tmp_path / "ota" / "boot_counter.json",
            versions_dir=tmp_path / "ota" / "versions",
        )

    def test_boot_start_increments_and_success_resets(self, tmp_path: Path) -> None:
        manager = self._manager(tmp_path)
        counter = tmp_path / "ota" / "boot_counter.json"

        manager.record_boot_start()
        assert json.loads(counter.read_text())["failed_boots"] == 1

        manager.record_boot_success()
        state = json.loads(counter.read_text())
        assert state["failed_boots"] == 0
        assert state["boot_success"] is True

    def test_set_version_remembers_the_previous_one(self, tmp_path: Path) -> None:
        manager = self._manager(tmp_path)

        manager.set_version("0.1.0")
        manager.set_version("0.2.0")

        state = json.loads((tmp_path / "ota" / "boot_counter.json").read_text())
        assert state["current_version"] == "0.2.0"
        assert state["previous_version"] == "0.1.0"

    def test_three_failed_boots_roll_back_to_the_previous_version(self, tmp_path: Path) -> None:
        manager = self._manager(tmp_path)
        versions = tmp_path / "ota" / "versions"
        (versions / "0.1.0").mkdir(parents=True)
        (versions / "0.1.0" / "marker.txt").write_text("old but working")
        (versions / "current").mkdir(parents=True)
        (versions / "current" / "marker.txt").write_text("new and broken")

        manager.set_version("0.1.0")
        manager.set_version("0.2.0")
        for _ in range(MAX_FAILED_BOOTS):
            manager.record_boot_start()

        assert (versions / "current" / "marker.txt").read_text() == "old but working"
        assert (versions / "failed").exists()
        state = json.loads((tmp_path / "ota" / "boot_counter.json").read_text())
        assert state["current_version"] == "0.1.0"
        assert state["failed_boots"] == 0

    def test_a_successful_boot_prevents_rollback(self, tmp_path: Path) -> None:
        manager = self._manager(tmp_path)
        versions = tmp_path / "ota" / "versions"
        (versions / "0.1.0").mkdir(parents=True)
        (versions / "current").mkdir(parents=True)
        manager.set_version("0.1.0")
        manager.set_version("0.2.0")

        for _ in range(MAX_FAILED_BOOTS * 2):
            manager.record_boot_start()
            manager.record_boot_success()

        assert not (versions / "failed").exists()

    def test_rollback_without_a_previous_version_is_a_no_op(self, tmp_path: Path) -> None:
        manager = self._manager(tmp_path)

        for _ in range(MAX_FAILED_BOOTS):
            manager.record_boot_start()

        assert not (tmp_path / "ota" / "versions" / "failed").exists()

    def test_rollback_when_previous_version_is_missing_on_disk_is_a_no_op(
        self, tmp_path: Path
    ) -> None:
        manager = self._manager(tmp_path)
        manager.set_version("0.1.0")
        manager.set_version("0.2.0")

        for _ in range(MAX_FAILED_BOOTS):
            manager.record_boot_start()

        assert not (tmp_path / "ota" / "versions" / "current").exists()

    def test_corrupt_counter_file_falls_back_to_a_clean_state(self, tmp_path: Path) -> None:
        manager = self._manager(tmp_path)
        counter = tmp_path / "ota" / "boot_counter.json"
        counter.write_text("{not json at all")

        manager.record_boot_start()

        assert json.loads(counter.read_text())["failed_boots"] == 1


class TestOTAUpdater:
    @staticmethod
    def _updater(tmp_path: Path, **config: object) -> OTAUpdater:
        rollback = RollbackManager(
            counter_file=tmp_path / "ota" / "boot_counter.json",
            versions_dir=tmp_path / "ota" / "versions",
        )
        return OTAUpdater(
            OTAConfig(versions_dir=str(tmp_path / "ota" / "versions"), **config),  # type: ignore[arg-type]
            verifier=MagicMock(),
            rollback=rollback,
        )

    @pytest.mark.asyncio
    async def test_no_update_url_configured_is_a_no_op(self, tmp_path: Path) -> None:
        updater = self._updater(tmp_path, update_url="")

        assert await updater.check_and_apply() is False

    @pytest.mark.asyncio
    async def test_older_remote_version_is_not_installed(self, tmp_path: Path) -> None:
        updater = self._updater(tmp_path, update_url="https://x", current_version="1.0.0")
        updater._fetch_manifest = _async_return({"version": "0.9.0"})  # type: ignore[method-assign]

        assert await updater.check_and_apply() is False

    @pytest.mark.asyncio
    async def test_double_digit_minor_version_is_recognised_as_newer(self, tmp_path: Path) -> None:
        """The regression this guards: 0.10.0 read as older than 0.9.0."""
        updater = self._updater(tmp_path, update_url="https://x", current_version="0.9.0")
        updater._fetch_manifest = _async_return(  # type: ignore[method-assign]
            {"version": "0.10.0", "bundle_url": "https://b", "signature_url": "https://s"}
        )
        installed: list[str] = []

        async def _download(_bundle: str, _sig: str) -> tuple[Path, Path]:
            return tmp_path / "b.tar.gz", tmp_path / "b.sig"

        async def _install(_path: Path, version: str) -> None:
            installed.append(version)

        updater._download_bundle = _download  # type: ignore[method-assign]
        updater._install_bundle = _install  # type: ignore[method-assign]

        assert await updater.check_and_apply() is True
        assert installed == ["0.10.0"]

    @pytest.mark.asyncio
    async def test_a_failed_verification_prevents_installation(self, tmp_path: Path) -> None:
        updater = self._updater(tmp_path, update_url="https://x", current_version="0.1.0")
        updater._fetch_manifest = _async_return(  # type: ignore[method-assign]
            {"version": "0.2.0", "bundle_url": "https://b", "signature_url": "https://s"}
        )
        installed: list[str] = []

        async def _download(_bundle: str, _sig: str) -> tuple[Path, Path]:
            return tmp_path / "b.tar.gz", tmp_path / "b.sig"

        async def _install(_path: Path, version: str) -> None:
            installed.append(version)

        updater._download_bundle = _download  # type: ignore[method-assign]
        updater._install_bundle = _install  # type: ignore[method-assign]
        updater._verifier.verify_bundle.side_effect = ValueError("bad signature")

        assert await updater.check_and_apply() is False
        assert installed == []

    @pytest.mark.asyncio
    async def test_missing_manifest_is_handled(self, tmp_path: Path) -> None:
        updater = self._updater(tmp_path, update_url="https://x")
        updater._fetch_manifest = _async_return(None)  # type: ignore[method-assign]

        assert await updater.check_and_apply() is False

    @pytest.mark.asyncio
    async def test_install_extracts_the_bundle_and_links_current(self, tmp_path: Path) -> None:
        updater = self._updater(tmp_path, update_url="https://x")
        bundle_path = tmp_path / "update.tar.gz"
        with tarfile.open(bundle_path, "w:gz") as tar:
            data = b"print('hello')"
            info = tarfile.TarInfo("app/main.py")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))

        await updater._install_bundle(bundle_path, "0.3.0")

        installed = tmp_path / "ota" / "versions" / "0.3.0" / "app" / "main.py"
        assert installed.read_bytes() == b"print('hello')"

    @pytest.mark.asyncio
    async def test_install_refuses_a_path_traversal_bundle(self, tmp_path: Path) -> None:
        updater = self._updater(tmp_path, update_url="https://x")
        bundle_path = tmp_path / "evil.tar.gz"
        with tarfile.open(bundle_path, "w:gz") as tar:
            data = b"pwned"
            info = tarfile.TarInfo("../../escaped.txt")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))

        with pytest.raises(ValueError, match="escapes"):
            await updater._install_bundle(bundle_path, "0.4.0")

        assert not (tmp_path / "escaped.txt").exists()

    @pytest.mark.asyncio
    async def test_start_records_a_boot_and_stop_is_clean(self, tmp_path: Path) -> None:
        updater = self._updater(tmp_path, update_url="", check_interval_s=0.01)

        await updater.start()
        await updater.stop()

        counter = json.loads((tmp_path / "ota" / "boot_counter.json").read_text())
        assert counter["failed_boots"] == 1

        updater.mark_boot_success()
        counter = json.loads((tmp_path / "ota" / "boot_counter.json").read_text())
        assert counter["failed_boots"] == 0

    def test_rollback_manager_is_injectable_so_no_app_directory_is_created(
        self, tmp_path: Path
    ) -> None:
        """Constructing an updater must not touch /app on a developer machine."""
        updater = self._updater(tmp_path, update_url="")

        assert updater._rollback._counter_file.is_relative_to(tmp_path)


def _async_return(value: object):
    async def _inner(*_args: object, **_kwargs: object) -> object:
        return value

    return _inner
