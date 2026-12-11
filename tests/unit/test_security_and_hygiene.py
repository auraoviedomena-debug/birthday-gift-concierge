"""Security, Secret Manager, non-deprecated model, and public-repo hygiene tests."""

from __future__ import annotations

from pathlib import Path
import re
import unittest

from app.config import DEPRECATED_MODEL_PREFIXES, SecretNotFoundError, SecretProvider

REPO_ROOT = Path(__file__).resolve().parents[2]

_HARDCODED_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z\-_]{30,}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----"),
)

_FORBIDDEN_INTERNAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\.corp\.google\.com", re.I),
    re.compile(r"//depot/google3", re.I),
    re.compile(r"/google/src/cloud/", re.I),
    re.compile(r"\bcorpagent-", re.I),
)


class _FakeSecretPayload:
    def __init__(self, text: str) -> None:
        self.data = text.encode("utf-8")


class _FakeSecretResponse:
    def __init__(self, text: str) -> None:
        self.payload = _FakeSecretPayload(text)


class _FakeSecretManagerClient:
    def __init__(self, secrets_map: dict[str, str]) -> None:
        self._secrets_map = secrets_map
        self.requested_paths: list[str] = []

    def access_secret_version(self, request: dict[str, str]) -> _FakeSecretResponse:
        name = request["name"]
        self.requested_paths.append(name)
        if name not in self._secrets_map:
            raise KeyError(name)
        return _FakeSecretResponse(self._secrets_map[name])


class TestSecurityAndPublicRepoHygiene(unittest.TestCase):
    """Ensure Secret Manager usage, zero hardcoded secrets, zero deprecated models, zero internal refs."""

    def test_secret_provider_fetches_from_secret_manager_and_caches(self) -> None:
        fake_client = _FakeSecretManagerClient(
            {
                "projects/demo-proj/secrets/gift-scout-calendar-credentials/versions/latest": (
                    '{"token":"synthetic-oauth-token"}'
                )
            }
        )
        provider = SecretProvider(
            project_id="demo-proj",
            allow_env_fallback=False,
            client=fake_client,
        )
        val1 = provider.get_secret("gift-scout-calendar-credentials", required=True)
        val2 = provider.get_secret("gift-scout-calendar-credentials", required=True)
        self.assertEqual(val1, '{"token":"synthetic-oauth-token"}')
        self.assertEqual(val1, val2)
        self.assertEqual(len(fake_client.requested_paths), 1)

        with self.assertRaises(SecretNotFoundError):
            provider.get_secret("missing-secret", required=True)

    def test_no_hardcoded_secrets_or_internal_references_anywhere_in_repo(self) -> None:
        scanned_files = 0
        for path in REPO_ROOT.rglob("*"):
            if not path.is_file():
                continue
            if any(part in {".git", ".venv", "__pycache__", ".pytest_cache"} for part in path.parts):
                continue
            if path.suffix not in {".py", ".tf", ".yml", ".yaml", ".json", ".toml", ".md", ".example", ""}:
                continue
            # Skip this test file itself where test regexes live.
            if path.resolve() == Path(__file__).resolve():
                continue
            # Skip observability PII unit test fixture strings.
            if path.name == "test_observability_and_pii.py":
                continue

            content = path.read_text(encoding="utf-8", errors="ignore")
            scanned_files += 1
            for pattern in _HARDCODED_SECRET_PATTERNS:
                self.assertIsNone(
                    pattern.search(content),
                    msg=f"Potential hardcoded secret found in {path.relative_to(REPO_ROOT)}",
                )
            for pattern in _FORBIDDEN_INTERNAL_PATTERNS:
                self.assertIsNone(
                    pattern.search(content),
                    msg=f"Internal reference found in public repo file {path.relative_to(REPO_ROOT)}",
                )
        self.assertGreater(scanned_files, 15)

    def test_no_bare_print_statements_in_app_runtime(self) -> None:
        print_re = re.compile(r"^\s*print\s*\(", re.MULTILINE)
        for path in (REPO_ROOT / "app").rglob("*.py"):
            content = path.read_text(encoding="utf-8")
            self.assertIsNone(
                print_re.search(content),
                msg=f"Use StructuredJsonLogger instead of bare print() in {path.relative_to(REPO_ROOT)}",
            )

    def test_no_deprecated_models_configured_in_code_evals_or_terraform(self) -> None:
        targets = [
            *(REPO_ROOT / "app").rglob("*.py"),
            *(REPO_ROOT / "deployment" / "terraform").rglob("*.tf"),
            REPO_ROOT / "tests" / "eval" / "eval_config.json",
            REPO_ROOT / ".env.example",
        ]
        for path in targets:
            if path.name == "config.py":
                # config.py defines DEPRECATED_MODEL_PREFIXES blocklist intentionally.
                continue
            content = path.read_text(encoding="utf-8").lower()
            for prefix in DEPRECATED_MODEL_PREFIXES:
                self.assertNotIn(
                    prefix,
                    content,
                    msg=f"Deprecated model prefix '{prefix}' referenced in {path.relative_to(REPO_ROOT)}",
                )


if __name__ == "__main__":
    unittest.main()
