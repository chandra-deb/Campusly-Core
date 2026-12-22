"""Ed25519 PEM keyring CLI helper for Core <-> AI Engine service auth.

Usage:
    python -m app.ai.keyring generate --kid core-local-k1 \
        --private-out .local/ai/core-private.pem \
        --public-dir ../campusly-ai-engine/.local/keys/core-pub
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Optional

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.messaging.keyring import (
    _atomic_write_bytes,
    load_ed25519_private_key,
    serialize_private_key_pkcs8_pem,
    validate_kid,
)


def serialize_public_key_spki_pem(private_key: Ed25519PrivateKey) -> bytes:
    """Serialize an Ed25519 public key as SubjectPublicKeyInfo PEM."""
    return private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )


def generate_pem_keypair(
    *,
    kid: str,
    private_out: Path,
    public_dir: Path,
    force: bool = False,
) -> Path:
    """Generate an Ed25519 keypair, writing 0600 private PEM and 0644 `<kid>.pem` public PEM."""
    validate_kid(kid)
    private_out = Path(private_out)
    public_out = Path(public_dir) / f"{kid}.pem"
    if private_out.exists() and not force:
        raise FileExistsError(f"Refusing to overwrite existing private key {private_out} without --force")

    private_key = Ed25519PrivateKey.generate()
    priv_pem = serialize_private_key_pkcs8_pem(private_key)
    verified = load_ed25519_private_key(priv_pem)
    pub_pem = serialize_public_key_spki_pem(verified)

    _atomic_write_bytes(private_out, priv_pem, 0o600)
    _atomic_write_bytes(public_out, pub_pem, 0o644)
    return public_out


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.ai.keyring",
        description="Generate Ed25519 PKCS#8/SPKI PEM keypairs for Core <-> AI Engine auth.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate", help="Generate private PEM and <kid>.pem public key")
    gen.add_argument("--kid", required=True, help="Key identifier (^[A-Za-z0-9._-]{1,128}$)")
    gen.add_argument("--private-out", required=True, type=Path, help="Output path for 0600 private PEM")
    gen.add_argument("--public-dir", required=True, type=Path, help="Directory for 0644 <kid>.pem public key")
    gen.add_argument("--force", action="store_true", help="Overwrite existing private key")

    args = parser.parse_args(argv)
    try:
        pub_path = generate_pem_keypair(
            kid=args.kid,
            private_out=args.private_out,
            public_dir=args.public_dir,
            force=args.force,
        )
        print(f"Generated Ed25519 key {args.kid}: private={args.private_out} public={pub_path}")
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
