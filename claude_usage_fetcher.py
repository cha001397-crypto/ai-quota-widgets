"""Claude Code (Pro/Max 구독) 5시간 · 주간 한도 조회기.

Claude Code CLI 로그인 시 생성되는 `~/.claude/.credentials.json`의 OAuth 토큰으로
`/usage` 화면과 같은 공식 엔드포인트(`/api/oauth/usage`)를 호출합니다.
메시지를 보내지 않으므로 토큰(사용량)을 소모하지 않습니다.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Tuple

from quota_fetcher import QuotaBucket, QuotaGroup, QuotaSnapshot, parse_iso_utc


USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
TOKEN_URL = "https://platform.claude.com/v1/oauth/token"
CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
OAUTH_BETA = "oauth-2025-04-20"
USER_AGENT = "claude-usage-widget/1.0"

# 응답 키 -> (표시 이름, window)
BUCKET_KEYS: List[Tuple[str, str, str]] = [
    ("five_hour", "5시간 한도", "5h"),
    ("seven_day", "주간 한도 (전체 모델)", "weekly"),
    ("seven_day_sonnet", "주간 한도 (Sonnet)", "weekly_sonnet"),
    ("seven_day_opus", "주간 한도 (Opus)", "weekly_opus"),
]


def credentials_path() -> Path:
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    base = Path(config_dir) if config_dir else Path.home() / ".claude"
    return base / ".credentials.json"


class AuthError(Exception):
    pass


def _load_credentials() -> Tuple[dict, dict]:
    path = credentials_path()
    if not path.is_file():
        raise AuthError("CLI 로그인 필요: 터미널에서 claude 실행 후 /login")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AuthError(f"인증 파일 읽기 실패: {exc}") from exc
    oauth = data.get("claudeAiOauth") or {}
    if not oauth.get("accessToken"):
        raise AuthError("CLI 로그인 필요: 터미널에서 claude 실행 후 /login")
    return data, oauth


def _is_expired(oauth: dict, skew_sec: int = 120) -> bool:
    exp = oauth.get("expiresAt")
    if not exp:
        return False
    try:
        return time.time() * 1000 >= float(exp) - skew_sec * 1000
    except (TypeError, ValueError):
        return False


def _http_json(req: urllib.request.Request, timeout: int) -> Tuple[int, Any]:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        try:
            parsed: Any = json.loads(body) if body else {}
        except json.JSONDecodeError:
            parsed = {"raw": body[:200]}
        return exc.code, parsed


def _refresh_token(timeout: int) -> dict:
    """만료된 액세스 토큰을 갱신하고 같은 파일에 다시 저장합니다 (CLI와 공유)."""
    data, oauth = _load_credentials()
    if not _is_expired(oauth):
        return oauth  # 그 사이 CLI가 이미 갱신함
    refresh = oauth.get("refreshToken")
    if not refresh:
        raise AuthError("토큰 만료: 터미널에서 claude 를 한 번 실행해 주세요")

    payload = {
        "grant_type": "refresh_token",
        "refresh_token": refresh,
        "client_id": CLIENT_ID,
    }
    scopes = oauth.get("scopes")
    if isinstance(scopes, list) and scopes:
        payload["scope"] = " ".join(scopes)

    req = urllib.request.Request(
        TOKEN_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    status, body = _http_json(req, timeout)
    if status != 200 or not isinstance(body, dict) or not body.get("access_token"):
        raise AuthError("토큰 갱신 실패: 터미널에서 claude 실행 후 /login")

    oauth = dict(oauth)
    oauth["accessToken"] = body["access_token"]
    if body.get("refresh_token"):
        oauth["refreshToken"] = body["refresh_token"]
    if body.get("expires_in"):
        oauth["expiresAt"] = int(time.time() * 1000 + float(body["expires_in"]) * 1000)
    data["claudeAiOauth"] = oauth

    path = credentials_path()
    tmp = path.with_suffix(".json.widget-tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return oauth


def _request_usage(token: str, timeout: int) -> Tuple[int, Any]:
    req = urllib.request.Request(
        USAGE_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-beta": OAUTH_BETA,
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="GET",
    )
    return _http_json(req, timeout)


def parse_usage(payload: dict, fetched_at: datetime, plan: str = "") -> QuotaSnapshot:
    buckets: List[QuotaBucket] = []
    for key, label, window in BUCKET_KEYS:
        item = payload.get(key)
        if not isinstance(item, dict) or item.get("utilization") is None:
            continue
        try:
            used = float(item["utilization"])
        except (TypeError, ValueError):
            continue
        buckets.append(
            QuotaBucket(
                id=f"claude-{key}",
                name=label,
                window=window,
                remaining_fraction=max(0.0, min(1.0, 1.0 - used / 100.0)),
                reset_time=parse_iso_utc(item.get("resets_at")),
            )
        )
    name = f"Claude {plan.capitalize()}".strip() if plan else "Claude"
    groups = [QuotaGroup(name=name, buckets=buckets)] if buckets else []
    err = None if buckets else "응답에 한도 정보가 없습니다"
    return QuotaSnapshot(groups=groups, fetched_at=fetched_at, raw_error=err)


def fetch_usage(timeout: int = 20) -> QuotaSnapshot:
    now = datetime.now(timezone.utc)
    try:
        _, oauth = _load_credentials()
        if _is_expired(oauth):
            oauth = _refresh_token(timeout)
        status, body = _request_usage(oauth["accessToken"], timeout)
        if status == 401:
            oauth = _refresh_token(timeout) if oauth.get("refreshToken") else oauth
            status, body = _request_usage(oauth["accessToken"], timeout)
    except AuthError as exc:
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error=str(exc))
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error=f"네트워크 오류: {reason}")

    if status == 429:
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error="조회가 너무 잦음 (잠시 후 자동 재시도)")
    if status == 401:
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error="인증 만료: 터미널에서 claude 실행 후 /login")
    if status != 200 or not isinstance(body, dict):
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error=f"조회 실패 (HTTP {status})")

    return parse_usage(body, datetime.now(timezone.utc), plan=str(oauth.get("subscriptionType") or ""))


if __name__ == "__main__":
    snap = fetch_usage()
    if snap.raw_error:
        print("ERROR:", snap.raw_error)
    for g in snap.groups:
        print(g.name)
        for b in g.buckets:
            print(f"  {b.name}: {100 - b.percent:.0f}% 사용 / 리셋 {b.reset_time}")
