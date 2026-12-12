"""Accept password hashes imported from the old PHP site.

PHP's password_hash() produced bcrypt hashes like ``$2y$10$...``. The legacy importer stores
them as ``php_bcrypt$<original hash>``. On the user's next successful login Django sees
``must_update`` and re-hashes the password with the preferred hasher, so the legacy hash
disappears without anyone having to reset their password.
"""

import bcrypt
from django.contrib.auth.hashers import BasePasswordHasher, mask_hash
from django.utils.crypto import constant_time_compare


class LegacyPHPBcryptHasher(BasePasswordHasher):
    algorithm = "php_bcrypt"

    def salt(self):  # never used to create new hashes
        raise NotImplementedError("php_bcrypt only verifies imported hashes")

    def encode(self, password, salt):
        raise NotImplementedError("php_bcrypt only verifies imported hashes")

    @staticmethod
    def _split(encoded: str) -> bytes:
        algorithm, php_hash = encoded.split("$", 1)
        if algorithm != LegacyPHPBcryptHasher.algorithm:
            raise ValueError("not a php_bcrypt hash")
        # $2y$ (PHP) and $2b$ (everyone else) are the same algorithm.
        if php_hash.startswith("$2y$"):
            php_hash = "$2b$" + php_hash[4:]
        return php_hash.encode("ascii")

    def verify(self, password, encoded):
        try:
            stored = self._split(encoded)
            candidate = bcrypt.hashpw(password.encode("utf-8"), stored)
        except ValueError:
            return False
        return constant_time_compare(candidate, stored)

    def safe_summary(self, encoded):
        return {"algorithm": self.algorithm, "hash": mask_hash(encoded.split("$", 1)[1])}

    def must_update(self, encoded):
        return True

    def harden_runtime(self, password, encoded):
        pass

    def decode(self, encoded):
        stored = self._split(encoded).decode("ascii")
        return {"algorithm": self.algorithm, "hash": stored, "salt": stored[:29]}
