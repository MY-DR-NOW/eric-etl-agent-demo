"""Who is asking: an approver label taken from the signed-in user, never from anything typed on a page.

Two ways to know the user, chosen by the setting `ERIC_AUTH`:
  * `os` (the default): the operating-system user who runs the website, so one local session is one person.
  * `proxy`: the team host behind the organisation's sign-in. The sign-in name comes in a header, and is believed only when the
    request really came from the trusted proxy address (`ERIC_TRUSTED_PROXY`). Without that check anyone could send the header.

Either way the name is looked up in a list of approvers kept OUTSIDE the repo (`ERIC_APPROVERS_FILE`, JSON like
`{"approvers": {"<sign-in name>": "Amaan"}}`). The result is a short label; logs and pages hold the label only, never the sign-in name.
A user who is not on the list gets an empty label: they can look at pages, they cannot approve. A missing or unreadable list means
nobody can approve.
"""

from __future__ import annotations

import getpass
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Mapping, Optional

LABEL_OK = re.compile(r"^[A-Za-z][A-Za-z0-9 .'\-]{0,39}$")
DEFAULT_HEADER = "X-Forwarded-User"
MODES = ("os", "proxy")


@dataclass(frozen=True)
class Who:
    label: str  # "" when the user is not on the approvers list
    mode: str


def load_approvers(path: Optional[Path]) -> Dict[str, str]:
    """Sign-in name (lower case) -> label. Anything unreadable or malformed gives an empty list."""
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        raw = data["approvers"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {
        str(k).strip().lower(): str(v)
        for k, v in raw.items()
        if str(k).strip() and isinstance(v, str) and LABEL_OK.match(v)
    }


def approvers_from_env(env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    e = os.environ if env is None else env
    p = e.get("ERIC_APPROVERS_FILE", "").strip()
    return load_approvers(Path(p) if p else None)


def mode_of(env: Optional[Mapping[str, str]] = None) -> str:
    e = os.environ if env is None else env
    m = e.get("ERIC_AUTH", "os").strip().lower()
    return m if m in MODES else "os"


def os_user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # no user name at all: nobody is identified
        return ""


def who(
    approvers: Mapping[str, str],
    mode: str,
    peer: str = "",
    headers: Optional[Mapping[str, str]] = None,
    env: Optional[Mapping[str, str]] = None,
    user: Optional[str] = None,
) -> Who:
    """The label for this request. Empty label = not an approver."""
    e = os.environ if env is None else env
    if mode == "proxy":
        trusted = e.get("ERIC_TRUSTED_PROXY", "").strip()
        if not trusted or peer != trusted:
            return Who("", mode)
        name = ""
        wanted = (e.get("ERIC_PROXY_USER_HEADER", "").strip() or DEFAULT_HEADER).lower()
        for k, v in (headers or {}).items():
            if str(k).lower() == wanted:
                name = str(v)
                break
    else:
        name = os_user() if user is None else user
    return Who(approvers.get(name.strip().lower(), ""), mode)
