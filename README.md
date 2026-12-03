# Antigravity 실시간 한도량 플로팅 위젯

공식 Antigravity CLI (`agy -p "/usage" --output-format json`)를 백그라운드에서 호출해 **토큰 소모 없이** 5시간 한도와 주간 한도를 실시간으로 표시하는 Windows 11 미니 플로팅 위젯입니다.

## 실행 방법
* **Antigravity 자동 실행 (기본, 백그라운드 상주 없음):** Antigravity 공식 Sidecar(`~/.gemini/config/sidecars/antigravity-quota-widget/sidecar.json`)로 등록되어 있어, PC에 상주 프로세스 없이 **Antigravity를 실행할 때 위젯 프로세스가 새로 실행되고, Antigravity를 닫으면 위젯 프로세스도 완전히 종료됩니다.**
* 수동 실행이 필요할 때는 `실행하기.vbs`를 더블클릭하면 콘솔 창 없이 바로 실행됩니다. (명령줄에서 `python antigravity_quota_widget.pyw --enable-sidecar` / `--disable-sidecar`로 Sidecar 등록을 전환할 수 있습니다.)

## 주요 기능
* **Antigravity 화면 볼 때만 표시 (기본 ON):** 다른 앱이나 화면으로 전환(또는 Antigravity 최소화)하면 위젯 프로세스를 종료하지 않고 화면에서만 즉시 숨겼다가, Antigravity로 돌아오면 포커스를 뺏지 않고 바로 다시 표시합니다.
* **Antigravity 실행 시 자동 시작 & 종료 시 완전 종료 (기본 ON):** 별도의 Windows 시작프로그램 상주 없이 Antigravity가 열릴 때만 실행되고, Antigravity가 닫히면 위젯 프로세스도 자동 종료됩니다. (설정에서 `Antigravity 종료 시 위젯도 완전 종료`를 끄고 `Windows 시작 시 자동 실행 (트레이 상주)`를 켜면 기존 트레이 상주 방식으로 전환할 수 있습니다.)
* **미니 모드 (기본):** 화면 구석에 작게 떠서 `5시간 한도`와 `주간 한도`의 잔여량(%), 게이지 바, 리셋 카운트다운을 한눈에 표시합니다.
* **상세 모드:** 위젯을 **더블클릭**하거나 `▾` 버튼을 누르면 `Gemini Models` 및 `Claude and GPT models` 전체 한도, 리셋 예정 시각(로컬 시간), 마지막 갱신 시점을 자세히 볼 수 있습니다.
* **모델 전환 (미니 모드):** 미니 바 왼쪽의 `Gemini` / `Claude·GPT` 라벨을 클릭하면 표시 모델을 전환할 수 있습니다.
* **자유 이동 & 위치 저장:** 위젯 아무 곳이나 드래그해 원하는 위치에 놓으면 위치와 설정이 `config.json`에 자동 저장됩니다.
* **설정 메뉴 (우클릭 또는 `⋮` / `⚙`):**
  * Antigravity 화면 볼 때만 표시
  * Antigravity 실행 시 자동 시작 (상주 안 함)
  * Antigravity 종료 시 위젯도 완전 종료
  * Antigravity 실행 연동
  * 자동 갱신 주기 (`30초` / `1분` / `2분` / `5분` / `수동`)
  * 투명도 (`100%` / `94%` / `85%` / `75%`)
  * 다크 / 라이트 테마
  * 항상 위 (Always on Top)
  * Windows 시작 시 자동 실행 (트레이 상주) 등록/해제
* **시스템 트레이 아이콘:** 숨겨져 있어도 트레이 아이콘 클릭으로 언제든 즉시 확인하거나 설정을 변경할 수 있습니다.

---

# Claude Code 한도량 위젯 (`claude_quota_widget.pyw`)

Claude Code(Pro/Max 구독)의 **5시간 한도**와 **주간 한도**를 상시 표시하는 위젯입니다. UI는 위 Antigravity 위젯과 같습니다(미니/상세 모드, 드래그, 트레이, 테마 등).

## 처음 한 번만: Claude Code CLI 로그인
위젯은 CLI 로그인 정보(`%USERPROFILE%\.claude\.credentials.json`)를 이용해 `/usage`와 같은 공식 API를 조회합니다(메시지를 보내지 않으므로 사용량 소모 없음). 데스크톱 앱은 로그인 정보를 앱 안에 따로 보관하기 때문에 CLI 로그인이 한 번 필요합니다.

1. PowerShell에서 CLI 설치: `irm https://claude.ai/install.ps1 | iex`
2. `claude` 실행 후 `/login` → 구독 계정으로 로그인 → 종료

토큰이 만료되면 위젯이 자동으로 갱신합니다.

## 자동 실행 / 자동 종료
* **열림:** `install_claude_hook.py`가 Claude Code의 `SessionStart` 훅(`~/.claude/settings.json`)에 등록되어 있어, Claude Code 세션이 시작되면 위젯이 뜹니다(이미 떠 있으면 하나만 유지).
* **닫힘:** Claude Code가 모두 꺼지고 15초가 지나면 위젯도 종료됩니다.
  * 데스크톱 앱은 창이 열려 있거나 최소화된 동안 '실행 중'으로 봅니다(창을 닫고 트레이에만 남아 있으면 종료로 판단).
  * 터미널에서 실행한 CLI는 프로세스가 있는 동안 '실행 중'입니다.
* **다른 프로그램으로 전환하면 숨김:** Claude 창이 맨 앞에 있을 때만 보이고, 다른 프로그램을 누르면 사라졌다가 Claude 창으로 돌아오면 다시 나타납니다. 다시 나타날 때 키보드 입력(포커스)을 가져가지 않습니다. 작업 표시줄·트레이를 클릭하는 동안에는 그대로 둡니다. 터미널에서 CLI를 쓰는 중이면 터미널 창도 Claude 창으로 봅니다. (우클릭 메뉴 "Claude 창이 아닐 때 숨기기"로 끌 수 있음)
* **모니터 따라가기:** 모니터가 여러 개면 Claude 창이 있는 모니터로 위젯이 따라갑니다. (우클릭 메뉴 "Claude 창이 있는 모니터 따라가기")
* `–` 버튼으로 숨기면 Claude 창으로 돌아와도 다시 나타나지 않습니다. 트레이 아이콘을 클릭하면 다시 보입니다.
* 훅 해제: `python install_claude_hook.py --remove` / 폴더를 옮겼다면 `python install_claude_hook.py`를 다시 실행하세요.
* 수동 실행: `start_claude_widget.vbs` 더블클릭 (Claude Code가 꺼져 있으면 15초 후 종료됩니다. 계속 띄우려면 메뉴에서 "Claude Code 종료 시 함께 종료"를 끄세요.)

## 표시 내용 및 설정
* 미니 모드: 5시간 / 주간(전체 모델) 남은 %와 리셋 카운트다운
* 상세 모드: 위 두 항목 + 주간 Sonnet / Opus 한도(계정에 있을 경우), 리셋 시각
* 우클릭 메뉴: 새로고침, 갱신 주기(1분/2분/5분/수동), 투명도, 테마, **사용량(%)으로 표시**(`/usage`처럼 "사용한 %"로 보기), Claude Code 종료 시 함께 종료, 항상 위
* 설정은 `claude_config.json`에 저장됩니다.
