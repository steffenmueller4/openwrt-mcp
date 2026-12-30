"""Removal of secrets from router output before it reaches the model.

The text patterns are adapted from paulomac1000/openwrt-mcp (MIT), see
THIRD_PARTY_NOTICES.md.
"""

import re

REDACTED = "<REDACTED>"

# UCI option names that hold secrets, e.g. key, key1, private_key, sae_password, auth_secret.
_SECRET_OPTION = re.compile(
    r"pass|pwd|psk|secret|token|credential|pincode|preshared|(?:^|_)pin$"
    r"|^[a-z]*key[0-9]*$|(?:^|_)key[0-9]*(?:$|_)|^r[01]kh$",
    re.IGNORECASE,
)
# Options that match the pattern above but only hold a public value or a setting.
_PUBLIC_OPTION = re.compile(
    r"^(?:public_key|key_mgmt|key_type|.*_rekey|(?:root)?passwordauth"
    r"|wpa_disable_eapol_key_retries|ppsk|ft_psk_generate_local)$",
    re.IGNORECASE,
)

# Whole keys that are harmless although other options of the same name may hold a secret.
# luci.flash_keep lists files to keep during a firmware upgrade, such as /etc/passwd.
_PUBLIC_KEYS = frozenset({"luci.flash_keep.passwd"})

_NAMES = (
    r"password|passwd|passphrase|psk|secret|token|private[_-]?key|preshared[_-]?key"
    r"|pre[_-]?shared|api[_-]?key|key"
)
_TEXT_PATTERNS = (
    (
        re.compile(r"-----BEGIN ([A-Z0-9 ]*PRIVATE KEY)-----.*?(?:-----END \1-----|\Z)", re.S),
        REDACTED,
    ),
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^\s/?#<>\"']*@", re.I), rf"\1{REDACTED}@"),
    (re.compile(r"\b(Authorization:\s*).+", re.I), rf"\1{REDACTED}"),
    (re.compile(r"\b(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.I), rf"\1{REDACTED}"),
    (
        re.compile(
            rf"(?<![A-Za-z0-9])((?:{_NAMES})[0-9]*[\"']?\s*[=:]\s*)"
            r"(?:'[^']*'|\"[^\"]*\"|[^\s'\"]\S*)",
            re.I,
        ),
        rf"\1{REDACTED}",
    ),
)


def redact_text(text: str) -> str:
    for pattern, replacement in _TEXT_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def is_secret_key(key: str) -> bool:
    """Decide for a full UCI key, such as wireless.default_radio0.key."""
    parts = key.split(".")
    return len(parts) > 2 and key not in _PUBLIC_KEYS and is_secret_option(parts[-1])


def is_secret_option(name: str) -> bool:
    return bool(_SECRET_OPTION.search(name)) and not _PUBLIC_OPTION.match(name)
