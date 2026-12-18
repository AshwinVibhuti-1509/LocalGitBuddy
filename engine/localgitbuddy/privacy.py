"""Conservative credential indicators; never return matched values or locations."""
import re

# High-signal token formats and literal assignments. This is not a DLP system.
# Unquoted assignments may also appear in Git function-context hunk headers.
_PATTERNS = (
    ('private_key', re.compile(r'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----')),
    ('provider_token', re.compile(r'(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|(?:AKIA|ASIA)[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{12,})(?![A-Za-z0-9_])')),
    ('credential_assignment', re.compile(r'''(?im)\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret|password|passwd|secret[_-]?key)[ \t]*(?:["'][ \t]*)?[:=][ \t]*["'][^"'\r\n]{8,}["']''')),
    ('credential_assignment_unquoted', re.compile(r'(?im)^(?:@@ -[0-9]+(?:,[0-9]+)? \+[0-9]+(?:,[0-9]+)? @@[ \t]+)?[-+ \t]*(?:export[ \t]+)?(?:api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret|password|passwd|secret[_-]?key)[ \t]*=[ \t]*[A-Za-z0-9_./+~-]{12,}[ \t]*(?=\r?$|#)')),
    ('authorization_header', re.compile(r'(?i)\bauthorization[ \t]*(?:["\'][ \t]*)?[:=][ \t]*["\']?Bearer[ \t]+[A-Za-z0-9._~+/-]{12,}')),
)


class SensitiveContentError(RuntimeError):
    """Inference blocked by the conservative privacy gate."""


def secret_indicators(text):
    """Return distinct indicator categories only, not credential text."""
    return tuple(name for name, pattern in _PATTERNS if pattern.search(text))


def require_inference_safe(text):
    if secret_indicators(text):
        raise SensitiveContentError('Potential credential detected; inference withheld.')
