"""Generate a salted verifier for a private Combined WS connector account."""

import hashlib
import secrets
from getpass import getpass


def main() -> None:
    password = getpass("New connector password: ")
    if not 16 <= len(password) <= 1024:
        raise SystemExit("Use a password between 16 and 1024 characters.")
    if getpass("Confirm connector password: ") != password:
        raise SystemExit("Passwords do not match.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode(), salt=salt, n=32768, r=8, p=1, dklen=32, maxmem=64 * 1024 * 1024,
    )
    print(f"OAUTH_ACCOUNT_PASSWORD_HASH={salt.hex()}:{digest.hex()}")


if __name__ == "__main__":
    main()
