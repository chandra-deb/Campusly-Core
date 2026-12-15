"""Ed25519 keyring management and CLI helper for the Messaging Engine.

Usage:
    python -m app.messaging.keyring generate --kid K --private-out P --public-json J
    python -m app.messaging.keyring public-json --kid K --private-in P --public-json J [--retire-kid OLD]

Key encoding contract:
    - Private keys are PKCS#8 PEM written atomically with mode 0600.
    - public.json maps kid -> standard Base64 (RFC 4648 with padding, matching
      Go's base64.StdEncoding) of the raw 32-byte Ed25519 public key, written
      atomically with mode 0644.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import re
import secrets
import sys
from typing import Dict, Iterable, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

KID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_SELF_TEST_PROBE = b"campusly-messaging-ed25519-self-test"


def validate_kid(kid: str) -> str:
    """Validate a key identifier against the engine identifier grammar."""
    if not isinstance(kid, str) or not KID_RE.fullmatch(kid):
        raise ValueError("Invalid key identifier (must match ^[A-Za-z0-9._-]{1,128}$)")
    return kid


def load_ed25519_private_key(pem_bytes: bytes) -> Ed25519PrivateKey:
    """Load an unencrypted PKCS#8 PEM Ed25519 private key and run a sign/verify self-test.

    Never echoes private key bytes in raised exceptions.
    """
    if not isinstance(pem_bytes, (bytes, bytearray)) or not bytes(pem_bytes).strip():
        raise ValueError("Messaging signing private key PEM is empty")
    try:
        key = serialization.load_pem_private_key(bytes(pem_bytes), password=None)
    except Exception as exc:
        raise ValueError("Failed to parse messaging signing private key as unencrypted PKCS#8 PEM") from exc

    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError(
            f"Messaging signing key must be Ed25519, got {type(key).__name__}"
        )

    try:
        signature = key.sign(_SELF_TEST_PROBE)
        key.public_key().verify(signature, _SELF_TEST_PROBE)
    except (InvalidSignature, Exception) as exc:
        raise ValueError("Messaging signing key failed Ed25519 sign/verify self-test") from exc

    return key


def serialize_private_key_pkcs8_pem(private_key: Ed25519PrivateKey) -> bytes:
    """Serialize an Ed25519 private key as unencrypted PKCS#8 PEM."""
    return private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


def public_key_standard_b64(private_key: Ed25519PrivateKey) -> str:
    """Encode the 32-byte raw Ed25519 public key using standard Base64 (matching Go StdEncoding)."""
    raw_public = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    if len(raw_public) != 32:
        raise ValueError("Unexpected Ed25519 public key length")
    return base64.b64encode(raw_public).decode("ascii")


def _atomic_write_bytes(target: Path, data: bytes, mode: int) -> None:
    """Atomically write bytes to target with strict file permissions."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)

    tmp_path: Optional[Path] = None
    fd: Optional[int] = None
    try:
        for _ in range(16):
            candidate = target.parent / f".{target.name}.{secrets.token_hex(8)}.tmp"
            try:
                fd = os.open(
                    str(candidate),
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    mode,
                )
                tmp_path = candidate
                break
            except FileExistsError:
                continue
        if fd is None or tmp_path is None:
            raise RuntimeError(f"Could not create temporary file next to {target}")

        os.fchmod(fd, mode)
        view = memoryview(data)
        total = 0
        while total < len(view):
            written = os.write(fd, view[total:])
            if written <= 0:
                raise OSError("Short write while writing key file")
            total += written
        os.fsync(fd)
        os.close(fd)
        fd = None

        os.replace(str(tmp_path), str(target))
        tmp_path = None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _load_existing_public_json(public_json_path: Path) -> Dict[str, str]:
    """Load an existing public.json keyring map if present."""
    if not public_json_path.exists():
        return {}
    raw_text = public_json_path.read_text(encoding="utf-8")
    if not raw_text.strip():
        return {}
    parsed = json.loads(raw_text)
    if not isinstance(parsed, dict):
        raise ValueError(f"{public_json_path} must contain a JSON object mapping kid to base64 public key")
    result: Dict[str, str] = {}
    for k, v in parsed.items():
        validate_kid(k)
        if not isinstance(v, str):
            raise ValueError(f"Invalid public key entry for kid {k!r} in {public_json_path}")
        decoded = base64.b64decode(v.encode("ascii"), validate=True)
        if len(decoded) != 32:
            raise ValueError(f"Invalid 32-byte Ed25519 public key for kid {k!r} in {public_json_path}")
        result[k] = v
    return result


def write_public_json(
    *,
    kid: str,
    private_key: Ed25519PrivateKey,
    public_json_path: Path,
    retire_kids: Optional[Iterable[str]] = None,
) -> Dict[str, str]:
    """Merge the key's public key into public.json (standard Base64), optionally retiring old kids."""
    validate_kid(kid)
    retire_set = set()
    for old_kid in retire_kids or ():
        validate_kid(old_kid)
        if old_kid == kid:
            raise ValueError(f"Cannot retire active kid {kid!r} in the same operation")
        retire_set.add(old_kid)

    keyring = _load_existing_public_json(public_json_path)
    keyring[kid] = public_key_standard_b64(private_key)
    for old_kid in retire_set:
        keyring.pop(old_kid, None)

    if not keyring:
        raise ValueError("Resulting public.json keyring must not be empty")

    payload = (json.dumps(keyring, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _atomic_write_bytes(public_json_path, payload, 0o644)
    return keyring


def generate_keypair(
    *,
    kid: str,
    private_out: Path,
    public_json_path: Path,
    force: bool = False,
) -> Dict[str, str]:
    """Generate a new Ed25519 keypair, writing atomic 0600 PEM and atomic 0644 merged public.json."""
    validate_kid(kid)
    if Path(private_out).exists() and not force:
        raise FileExistsError(
            f"Refusing to overwrite existing private key {private_out} without --force"
        )
    private_key = Ed25519PrivateKey.generate()
    pem_bytes = serialize_private_key_pkcs8_pem(private_key)
    # Self-test serialized PEM round-trip before writing.
    verified_key = load_ed25519_private_key(pem_bytes)
    _atomic_write_bytes(private_out, pem_bytes, 0o600)
    return write_public_json(
        kid=kid,
        private_key=verified_key,
        public_json_path=public_json_path,
    )


def export_public_json(
    *,
    kid: str,
    private_in: Path,
    public_json_path: Path,
    retire_kids: Optional[Iterable[str]] = None,
) -> Dict[str, str]:
    """Read an existing PKCS#8 PEM key and write/merge its public key into public.json."""
    validate_kid(kid)
    pem_bytes = Path(private_in).read_bytes()
    private_key = load_ed25519_private_key(pem_bytes)
    return write_public_json(
        kid=kid,
        private_key=private_key,
        public_json_path=public_json_path,
        retire_kids=retire_kids,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.messaging.keyring",
        description="Manage Ed25519 signing keys and Engine public.json keyrings.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="Generate a new Ed25519 keypair and merge into public.json")
    gen.add_argument("--kid", required=True, help="Key identifier (^[A-Za-z0-9._-]{1,128}$)")
    gen.add_argument("--private-out", required=True, type=Path, help="Output path for 0600 PKCS#8 PEM private key")
    gen.add_argument("--public-json", required=True, type=Path, help="Path for 0644 standard-Base64 public.json")
    gen.add_argument(
        "--force",
        action="store_true",
        help="Overwrite --private-out if it already exists",
    )

    pub = sub.add_parser("public-json", help="Export an existing PKCS#8 PEM private key into public.json")
    pub.add_argument("--kid", required=True, help="Key identifier (^[A-Za-z0-9._-]{1,128}$)")
    pub.add_argument("--private-in", required=True, type=Path, help="Input path for PKCS#8 PEM private key")
    pub.add_argument("--public-json", required=True, type=Path, help="Path for 0644 standard-Base64 public.json")
    pub.add_argument(
        "--retire-kid",
        action="append",
        default=[],
        help="Optional old key identifier to remove from public.json (repeatable)",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            keyring = generate_keypair(
                kid=args.kid,
                private_out=args.private_out,
                public_json_path=args.public_json,
                force=args.force,
            )
            print(f"Generated Ed25519 key {args.kid} ({len(keyring)} key(s) in {args.public_json})")
            return 0
        if args.command == "public-json":
            keyring = export_public_json(
                kid=args.kid,
                private_in=args.private_in,
                public_json_path=args.public_json,
                retire_kids=args.retire_kid,
            )
            print(f"Updated {args.public_json} with kid {args.kid} ({len(keyring)} key(s) active)")
            return 0
        parser.error(f"Unknown command: {args.command}")
        return 2
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
