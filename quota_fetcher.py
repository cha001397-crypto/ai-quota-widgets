"""Antigravity CLI (`/usage`) quota fetcher and parser."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional


CREATE_NO_WINDOW = 0x08000000


@dataclass
class QuotaBucket:
    id: str
    name: str
    window: str  # "5h", "weekly", or raw label
    remaining_fraction: float  # 0.0 ~ 1.0
    reset_time: Optional[datetime]  # timezone-aware UTC datetime, or None if unused
    description: str = ""

    @property
    def percent(self) -> float:
        return max(0.0, min(100.0, self.remaining_fraction * 100.0))

    @property
    def is_5h(self) -> bool:
        w = self.window.lower()
        return w in ("5h", "5hour", "five_hour") or "five hour" in self.name.lower() or "5h" in self.id.lower()

    @property
    def is_weekly(self) -> bool:
        w = self.window.lower()
        return w in ("weekly", "7d", "week") or "weekly" in self.name.lower() or "weekly" in self.id.lower()


@dataclass
class QuotaGroup:
    name: str
    description: str = ""
    buckets: List[QuotaBucket] = field(default_factory=list)

    @property
    def short_name(self) -> str:
        low = self.name.lower()
        if "gemini" in low:
            return "Gemini"
        if "claude" in low or "gpt" in low:
            return "Claude·GPT"
        return self.name[:14]

    @property
    def five_hour(self) -> Optional[QuotaBucket]:
        for b in self.buckets:
            if b.is_5h:
                return b
        return None

    @property
    def weekly(self) -> Optional[QuotaBucket]:
        for b in self.buckets:
            if b.is_weekly:
                return b
        return None


@dataclass
class QuotaSnapshot:
    groups: List[QuotaGroup]
    fetched_at: datetime
    description: str = ""
    raw_error: Optional[str] = None


def find_agy_binary() -> Optional[str]:
    """Locate the official Antigravity CLI (`agy.exe`) reliably."""
    candidates: List[Path] = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "agy" / "bin" / "agy.exe")
    user_profile = os.environ.get("USERPROFILE")
    if user_profile:
        candidates.append(Path(user_profile) / "AppData" / "Local" / "agy" / "bin" / "agy.exe")
        candidates.append(Path(user_profile) / ".local" / "bin" / "agy.exe")

    for path in candidates:
        if path.is_file():
            return str(path)

    which = shutil.which("agy")
    if which:
        return which
    return None


def parse_iso_utc(ts: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 UTC timestamp; treat Unix epoch (<= 1971) as None (unused)."""
    if not ts or not isinstance(ts, str):
        return None
    ts = ts.strip()
    if not ts:
        return None
    try:
        if ts.endswith("Z"):
            dt = datetime.fromisoformat(ts[:-1] + "+00:00")
        else:
            dt = datetime.fromisoformat(ts)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        if dt.year <= 1971:
            return None
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _parse_tsv_fallback(text: str) -> List[QuotaGroup]:
    """Fallback parser for tab-separated text output from `agy -p /usage`."""
    groups_map: dict[str, QuotaGroup] = {}
    for line in text.splitlines():
        parts = [p.strip() for p in line.split("\t")]
        if len(parts) < 3:
            continue
        group_name, label, pct_str = parts[0], parts[1], parts[2]
        reset_str = parts[3] if len(parts) >= 4 else ""
        m = re.search(r"(\d+(?:\.\d+)?)\s*%", pct_str)
        if not m:
            continue
        frac = float(m.group(1)) / 100.0
        low_label = label.lower()
        window = "5h" if ("five hour" in low_label or "5h" in low_label or "5-hour" in low_label) else (
            "weekly" if "weekly" in low_label else label
        )
        bucket = QuotaBucket(
            id=f"{group_name.lower().replace(' ', '-')}-{window}",
            name=label,
            window=window,
            remaining_fraction=frac,
            reset_time=parse_iso_utc(reset_str),
        )
        if group_name not in groups_map:
            groups_map[group_name] = QuotaGroup(name=group_name)
        groups_map[group_name].buckets.append(bucket)
    return list(groups_map.values())


def parse_usage_json(raw_stdout: str, fetched_at: Optional[datetime] = None) -> QuotaSnapshot:
    """Parse stdout from `agy -p "/usage" --output-format json`."""
    now = fetched_at or datetime.now(timezone.utc)
    payload = json.loads(raw_stdout)

    status = str(payload.get("status", "")).upper()
    if status and status != "SUCCESS":
        err = payload.get("error") or f"agy returned status={status}"
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error=str(err))

    command = payload.get("command") or {}
    data = command.get("data") or {}
    raw_groups = data.get("groups") or []

    groups: List[QuotaGroup] = []
    for g in raw_groups:
        buckets: List[QuotaBucket] = []
        for b in g.get("buckets") or []:
            frac_val = b.get("remaining_fraction")
            if frac_val is None:
                continue
            try:
                frac = float(frac_val)
            except (TypeError, ValueError):
                continue
            buckets.append(
                QuotaBucket(
                    id=str(b.get("id", "")),
                    name=str(b.get("name", "")),
                    window=str(b.get("window", "")),
                    remaining_fraction=frac,
                    reset_time=parse_iso_utc(b.get("reset_time")),
                    description=str(b.get("description", "")),
                )
            )
        groups.append(
            QuotaGroup(
                name=str(g.get("name", "Unknown")),
                description=str(g.get("description", "")),
                buckets=buckets,
            )
        )

    if not groups and payload.get("response"):
        groups = _parse_tsv_fallback(str(payload["response"]))

    return QuotaSnapshot(
        groups=groups,
        fetched_at=now,
        description=str(data.get("description", "")),
    )


def fetch_quota(timeout: int = 30) -> QuotaSnapshot:
    """Run `agy -p "/usage" --output-format json` without flashing a console window."""
    agy_bin = find_agy_binary()
    now = datetime.now(timezone.utc)
    if not agy_bin:
        return QuotaSnapshot(
            groups=[],
            fetched_at=now,
            raw_error="agy CLI를 찾을 수 없습니다. (%LOCALAPPDATA%\\agy\\bin\\agy.exe)",
        )

    try:
        proc = subprocess.run(
            [agy_bin, "-p", "/usage", "--output-format", "json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired:
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error="조회 시간 초과 (30초)")
    except OSError as exc:
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error=f"agy 실행 실패: {exc}")

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()

    if not stdout:
        err_msg = stderr.splitlines()[-1] if stderr else f"응답 없음 (exit={proc.returncode})"
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error=err_msg)

    try:
        return parse_usage_json(stdout, fetched_at=datetime.now(timezone.utc))
    except json.JSONDecodeError:
        groups = _parse_tsv_fallback(stdout)
        if groups:
            return QuotaSnapshot(groups=groups, fetched_at=datetime.now(timezone.utc))
        snippet = (stderr or stdout)[:160]
        return QuotaSnapshot(groups=[], fetched_at=now, raw_error=f"응답 파싱 실패: {snippet}")


def format_percent(fraction: float) -> str:
    pct = max(0.0, min(100.0, fraction * 100.0))
    if pct >= 99.95:
        return "100%"
    if pct <= 0.05:
        return "0%"
    return f"{pct:.1f}%"


def format_countdown(reset_time: Optional[datetime], now: Optional[datetime] = None, compact: bool = False) -> str:
    if reset_time is None:
        return "미사용" if not compact else "대기"
    cur = now or datetime.now(timezone.utc)
    delta = int((reset_time - cur).total_seconds())
    if delta <= 0:
        return "곧 리셋"
    days, rem = divmod(delta, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)

    if compact:
        if days > 0:
            return f"{days}d {hours}h"
        if hours > 0:
            return f"{hours}h {minutes:02d}m"
        if minutes > 0:
            return f"{minutes}m {seconds:02d}s"
        return f"{seconds}s"

    if days > 0:
        return f"{days}일 {hours}시간 남음"
    if hours > 0:
        return f"{hours}시간 {minutes}분 남음"
    if minutes > 0:
        return f"{minutes}분 {seconds:02d}초 남음"
    return f"{seconds}초 남음"


def format_reset_local(reset_time: Optional[datetime]) -> str:
    if reset_time is None:
        return "사용 시 카운트 시작"
    local_dt = reset_time.astimezone()
    now_local = datetime.now().astimezone()
    weekdays = ["월", "화", "수", "목", "금", "토", "일"]
    wd = weekdays[local_dt.weekday()]
    if local_dt.date() == now_local.date():
        return f"오늘 {local_dt.strftime('%H:%M')} 리셋"
    delta_days = (local_dt.date() - now_local.date()).days
    if delta_days == 1:
        return f"내일 {local_dt.strftime('%H:%M')} 리셋"
    return f"{local_dt.strftime('%m/%d')}({wd}) {local_dt.strftime('%H:%M')} 리셋"


def short_model_summary(description: str) -> str:
    """Turn 'Models within this group: A, B, C' into a concise bullet list."""
    if not description:
        return ""
    if ":" in description:
        description = description.split(":", 1)[1].strip()
    names = [n.strip() for n in description.split(",") if n.strip()]
    if len(names) > 4:
        return " · ".join(names[:4]) + f" 외 {len(names) - 4}개"
    return " · ".join(names)
