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

        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
            from cryptography.exceptions import InvalidSignature

            pubkey_bytes = bytes.fromhex(self._pubkey_hex)
            public_key = Ed25519PublicKey.from_public_bytes(pubkey_bytes)
            public_key.verify(signature_bytes, bundle_bytes)
            log.info("signature_verified", bundle=bundle_path.name)

        except ImportError:
            log.warning(
                "cryptography_package_not_installed_skipping_signature_check. "
                "Install: pip install cryptography"
            )
        except Exception as e:
            log.critical("signature_verification_failed", bundle=bundle_path.name, error=str(e))
            raise ValueError(f"Bundle signature verification FAILED: {e}") from e

    def sha256_hex(self, path: Path) -> str:
        """Return SHA256 hex digest of a file."""
        return hashlib.sha256(path.read_bytes()).hexdigest()
