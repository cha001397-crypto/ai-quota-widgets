# AI 실시간 한도량 플로팅 위젯 (Antigravity & Claude Code)

**Antigravity**와 **Claude Code(Pro/Max)**의 **5시간 한도**와 **주간 한도**를 토큰(사용량) 소모 없이 실시간으로 표시하는 Windows 10/11용 경량 플로팅 미니 위젯 모음입니다.

* **백그라운드 상주 없음:** 평소에는 실행되지 않다가 Antigravity 또는 Claude Code를 켤 때만 위젯이 자동으로 뜨고, 앱을 닫으면 위젯도 깔끔하게 종료됩니다.
* **다른 화면 가리지 않음:** 다른 앱으로 전환하거나 창을 최소화하면 위젯이 자동으로 숨겨졌다가, 돌아오면 포커스를 뺏지 않고 바로 다시 나타납니다.
* **원하는 위젯만 선택 설치:** 설치 스크립트에서 Antigravity만, Claude Code만, 또는 둘 다 선택해 등록할 수 있습니다.

---

## 빠른 설치 (Windows 10/11)

1. 이 저장소를 다운로드(GitHub `Code → Download ZIP` 후 압축 해제, 또는 `git clone`)해 **계속 보관할 폴더**에 둡니다.
2. 폴더 안의 **`설치.bat`**을 더블클릭합니다. *(또는 PowerShell에서 `.\install.ps1` 실행)*
   * Python 3.10+ 및 필수 패키지(`Pillow`)를 자동 확인·설치합니다.
   * 설치 대상 선택:
     * `1` Antigravity 한도 위젯만
     * `2` Claude Code 한도 위젯만
     * `3` 둘 다 설치 (기본값)
   * 선택한 위젯의 자동 실행 연동(Antigravity Sidecar / Claude Code `SessionStart` 훅)을 자동으로 등록합니다.

> **참고:** 설치 후 폴더를 다른 위치로 옮겼다면 `설치.bat`을 한 번만 다시 실행해 주세요.

### 사전 조건 (최초 1회)

| 위젯 | 필요한 사전 조건 |
| :--- | :--- |
| **Antigravity 위젯** | Antigravity 앱 로그인 + 공식 `agy` CLI 설치<br>PowerShell: `irm https://antigravity.google/cli/install.ps1 \| iex` *(설치.bat에서 자동 안내)* |
| **Claude Code 위젯** | Claude Code CLI 설치 및 `/login` 1회 로그인 (`~/.claude/.credentials.json` 생성)<br>PowerShell: `irm https://claude.ai/install.ps1 \| iex` → `claude` 실행 → `/login` |

---

## 제거 방법

* 폴더 안의 **`제거.bat`**을 더블클릭(또는 PowerShell에서 `.\install.ps1 -Uninstall`)하면 등록된 Antigravity Sidecar, Claude Code 훅, Windows 시작프로그램 항목이 모두 깔끔하게 해제됩니다.
* 이후 원하면 폴더를 삭제하면 됩니다.

---

## 1. Antigravity 한도 위젯 (`antigravity_quota_widget.pyw`)

공식 Antigravity CLI(`agy -p "/usage" --output-format json`)를 숨김 ConPTY/데스크톱 환경에서 호출해 콘솔 창 번쩍임 없이 잔여 한도를 표시합니다.

### 주요 기능
* **자동 시작 · 자동 종료 (상주 안 함):** Antigravity 공식 Sidecar(`~/.gemini/config/sidecars/antigravity-quota-widget/sidecar.json`)로 연동되어 Antigravity를 켤 때 자동 실행되고 닫으면 자동 종료됩니다.
* **활성 화면 연동 자동 숨김:** 다른 앱/화면으로 전환하거나 Antigravity를 최소화하면 위젯을 화면에서만 숨겼다가, Antigravity로 돌아오면 포커스를 뺏지 않고 바로 다시 표시합니다.
* **미니 모드 / 상세 모드:**
  * 미니 모드: `5시간 한도`와 `주간 한도` 잔여량(%), 게이지 바, 리셋 카운트다운 표시. 왼쪽의 `Gemini` / `Claude·GPT` 라벨 클릭으로 모델 그룹 전환.
  * 상세 모드: 위젯 **더블클릭** 또는 `▾` 버튼으로 전체 모델 그룹 한도, 로컬 리셋 시각, 최근 갱신 시점 확인.
* **설정 메뉴 (우클릭 또는 `⋮` / `⚙`):**
  * Antigravity 화면 볼 때만 표시
  * Antigravity 실행 시 자동 시작 (상주 안 함)
  * Antigravity 종료 시 위젯도 완전 종료
  * 자동 갱신 주기 (`30초` / `1분` / `2분` / `5분` / `수동`)
  * 투명도 (`100%` / `94%` / `85%` / `75%`) · 다크 / 라이트 테마 · 항상 위
  * Windows 시작 시 자동 실행 (기존 트레이 상주 방식 전환용)
* **수동 실행:** `실행하기.vbs` 더블클릭 (설정은 `config.json`에 자동 저장)

---

## 2. Claude Code 한도 위젯 (`claude_quota_widget.pyw`)

Claude Code CLI 로그인 정보(`~/.claude/.credentials.json`)를 이용해 `/usage`와 동일한 공식 OAuth 엔드포인트(`/api/oauth/usage`)를 조회합니다. 메시지를 보내지 않으므로 사용량을 소모하지 않으며, 만료된 토큰도 자동 갱신합니다.

### 주요 기능
* **자동 시작 · 자동 종료:** `install_claude_hook.py`가 Claude Code의 `SessionStart` 훅(`~/.claude/settings.json`)에 등록되어 세션이 시작되면 위젯이 뜨고, Claude Code가 모두 종료되고 15초가 지나면 위젯도 자동 종료됩니다.
* **활성 화면 연동 & 모니터 따라가기:** Claude 창이 활성 상태일 때만 표시되고, 다중 모니터 환경에서 Claude 창이 있는 모니터로 위젯도 따라갑니다.
* **모서리 드래그 크기 조절:** 위젯 모서리를 드래그해 글꼴/게이지 배율을 자유롭게 조절할 수 있습니다.
* **미니 모드 / 상세 모드:**
  * 미니 모드: 5시간 / 주간(전체 모델) 한도 % 및 리셋 카운트다운
  * 상세 모드: 주간 Sonnet / Opus 한도(계정에 포함된 경우) 및 리셋 시각 표시
* **설정 메뉴 (우클릭 또는 `⋮` / `⚙`):** 새로고침, 갱신 주기(`1분`/`2분`/`5분`/`수동`), 투명도, 테마, **사용량(%)으로 표시**(`/usage`처럼 사용한 %로 보기), Claude 창 볼 때만 표시, Claude 창 모니터 따라가기, Claude 종료 시 함께 종료, 항상 위
* **수동 실행:** `start_claude_widget.vbs` 더블클릭 (설정은 `claude_config.json`에 자동 저장)

---

## 파일 구성

```text
├── 설치.bat                     # 원클릭 설치 (더블클릭)
├── 제거.bat                     # 원클릭 자동 실행 해제 (더블클릭)
├── install.ps1                  # PowerShell 설치/해제 스크립트 (-Target antigravity|claude|all, -Uninstall)
├── requirements.txt             # Python 의존성 (Pillow)
├── antigravity_quota_widget.pyw # Antigravity 한도 위젯 UI
├── quota_fetcher.py             # Antigravity CLI 조회기 (ConPTY + 숨김 데스크톱)
├── 실행하기.vbs                  # Antigravity 위젯 수동 실행
├── claude_quota_widget.pyw      # Claude Code 한도 위젯 UI
├── claude_usage_fetcher.py      # Claude Code OAuth 한도 조회기
├── install_claude_hook.py       # Claude Code SessionStart 훅 등록/해제
├── start_claude_widget.vbs      # Claude Code 위젯 수동 실행
├── tray_icon.py                 # 공용 Windows 시스템 트레이 모듈
├── app_icon.ico                 # Antigravity 위젯 아이콘
└── claude_icon.ico              # Claude Code 위젯 아이콘
```

---

## 자주 묻는 질문

* **Q. `agy CLI를 찾을 수 없습니다` 오류가 뜹니다.**
  * PowerShell에서 `irm https://antigravity.google/cli/install.ps1 | iex`를 실행해 `agy` CLI를 설치한 뒤 새로고침하세요.
* **Q. Claude 위젯에 `CLI 로그인 필요`가 뜹니다.**
  * 데스크톱 앱과 별개로 터미널에서 `claude` 실행 후 `/login`을 1회 진행해야 `~/.claude/.credentials.json`이 생성됩니다.
* **Q. 위젯 위치가 화면 밖으로 나가거나 설정을 초기화하고 싶습니다.**
  * 위젯을 종료한 뒤 폴더 안의 `config.json`(Antigravity) 또는 `claude_config.json`(Claude)을 삭제하고 다시 실행하면 기본 위치로 초기화됩니다.
