"""Module: drone.ota_updater.signature_verify

Purpose: Verify cryptographic signatures on OTA update bundles before installing.
Uses Ed25519 signatures (small, fast, resistant to side-channel attacks).

Safety:
    - NEVER install an update without a valid signature.
    - Public key is embedded in the firmware — cannot be changed over-the-air.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import structlog

log = structlog.get_logger(__name__)

# The public key is embedded here — in production, load from a secure hardware store
# This is a placeholder — replace with your actual Ed25519 public key bytes
EMBEDDED_PUBLIC_KEY_HEX = (
    "0000000000000000000000000000000000000000000000000000000000000000"  # REPLACE IN PRODUCTION
)


class SignatureVerifier:
    """Verify Ed25519 signatures on OTA update bundles.

    Example:
        ```python
        verifier = SignatureVerifier()
        verifier.verify_bundle(bundle_path, signature_path)
        ```
    """

    def __init__(self, public_key_hex: str | None = None) -> None:
        self._pubkey_hex = public_key_hex or EMBEDDED_PUBLIC_KEY_HEX

    def verify_bundle(self, bundle_path: Path, signature_path: Path) -> None:
        """Verify the OTA bundle against its detached Ed25519 signature.

        Args:
            bundle_path: Path to the .tar.gz update bundle.
            signature_path: Path to the .sig file (64 bytes, Ed25519).

        Raises:
            ValueError: if signature verification fails.
            FileNotFoundError: if either file is missing.
        """
        if not bundle_path.exists():
            raise FileNotFoundError(f"Bundle not found: {bundle_path}")
        if not signature_path.exists():
            raise FileNotFoundError(f"Signature not found: {signature_path}")

        bundle_bytes = bundle_path.read_bytes()
        signature_bytes = signature_path.read_bytes()

        if self._pubkey_hex == EMBEDDED_PUBLIC_KEY_HEX:
            # The placeholder key cannot verify anything. Refuse rather than
            # attempt a verification whose failure would be indistinguishable
            # from a genuinely bad signature.
            raise ValueError(
                "OTA public key is still the all-zero placeholder — refusing to "
                "verify. Provision the real Ed25519 public key before enabling OTA."
            )

        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        except ImportError as exc:
            # Fail CLOSED. Skipping the check here would accept any bundle,
            # signed or not, on any machine missing the dependency — which is
            # precisely the machine an attacker would target.
            log.critical("cryptography_package_missing_refusing_unverified_bundle")
            raise ValueError(
                "cryptography package is not installed, so the bundle signature "
                "cannot be verified. Refusing the update. Install: pip install cryptography"
            ) from exc

        try:
            pubkey_bytes = bytes.fromhex(self._pubkey_hex)
            public_key = Ed25519PublicKey.from_public_bytes(pubkey_bytes)
            public_key.verify(signature_bytes, bundle_bytes)
            log.info("signature_verified", bundle=bundle_path.name)
        except Exception as e:
            log.critical("signature_verification_failed", bundle=bundle_path.name, error=str(e))
            raise ValueError(f"Bundle signature verification FAILED: {e}") from e

    def sha256_hex(self, path: Path) -> str:
        """Return SHA256 hex digest of a file."""
        return hashlib.sha256(path.read_bytes()).hexdigest()
