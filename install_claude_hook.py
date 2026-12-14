"""Claude Code SessionStart 훅에 한도 위젯 자동 실행을 등록/해제합니다.

    python install_claude_hook.py            # 등록 (폴더를 옮겼다면 다시 실행)
    python install_claude_hook.py --remove   # 해제

Claude Code는 Windows에서 훅을 Git Bash로 실행하는데, 한글 경로가 깨질 수 있어서
영문 경로(~/.claude/hooks)에 UTF-16 런처를 두고 그 파일을 호출하게 합니다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
HOME = Path.home()
SETTINGS = HOME / ".claude" / "settings.json"
LAUNCHER = HOME / ".claude" / "hooks" / "claude_usage_widget.vbs"
MARKER = "claude_usage_widget.vbs"


def _load_settings() -> dict:
    if SETTINGS.is_file():
        text = SETTINGS.read_text(encoding="utf-8").strip()
        return json.loads(text) if text else {}
    return {}


def _save_settings(cfg: dict) -> None:
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _strip_our_hook(cfg: dict) -> None:
    groups = cfg.get("hooks", {}).get("SessionStart", [])
    kept = []
    for grp in groups:
        hooks = [h for h in grp.get("hooks", []) if MARKER not in str(h.get("command", ""))]
        if hooks:
            grp["hooks"] = hooks
            kept.append(grp)
    if "hooks" in cfg:
        if kept:
            cfg["hooks"]["SessionStart"] = kept
        else:
            cfg["hooks"].pop("SessionStart", None)
        if not cfg["hooks"]:
            cfg.pop("hooks")


def _resolve_pythonw() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe":
        cand = exe.with_name("pythonw.exe")
        if cand.is_file():
            return str(cand)
    return str(exe)


def install() -> None:
    pyw_exact = _resolve_pythonw()
    body = (
        "' Launch the Claude Code usage widget (called by the SessionStart hook)\r\n"
        'Set WshShell = CreateObject("WScript.Shell")\r\n'
        'Set fso = CreateObject("Scripting.FileSystemObject")\r\n'
        f'appDir = "{APP_DIR}"\r\n'
        "WshShell.CurrentDirectory = appDir\r\n"
        f'pywPath = "{pyw_exact}"\r\n'
        'If Not fso.FileExists(pywPath) Then pywPath = WshShell.ExpandEnvironmentStrings("%LOCALAPPDATA%\\Python\\bin\\pythonw.exe")\r\n'
        'If Not fso.FileExists(pywPath) Then pywPath = "pythonw.exe"\r\n'
        'WshShell.Run """" & pywPath & """ """ & appDir & "\\claude_quota_widget.pyw""", 0, False\r\n'
    )
    LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
    LAUNCHER.write_text(body, encoding="utf-16")  # BOM 포함: wscript가 한글 경로를 올바르게 읽음

    cfg = _load_settings()
    _strip_our_hook(cfg)
    cfg.setdefault("hooks", {}).setdefault("SessionStart", []).append(
        {"hooks": [{"type": "command", "command": f'wscript.exe "{LAUNCHER.as_posix()}"', "timeout": 10}]}
    )
    _save_settings(cfg)
    print(f"등록 완료: {SETTINGS}")


def remove() -> None:
    cfg = _load_settings()
    _strip_our_hook(cfg)
    _save_settings(cfg)
    if LAUNCHER.exists():
        LAUNCHER.unlink()
    print("해제 완료")


if __name__ == "__main__":
    remove() if "--remove" in sys.argv else install()
