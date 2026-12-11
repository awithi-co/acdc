# ACDC

[![Tests](https://github.com/awithi-co/acdc/actions/workflows/test.yml/badge.svg)](https://github.com/awithi-co/acdc/actions/workflows/test.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**열려 있는 Claude Code와 Codex 세션이 서로 대화하게 합니다.**

Claude에게 "이 설계 Codex랑 같이 검토해줘"라고 하면, ACDC가 이미 열려 있는 세션을 찾고 상대를 한 번만 고르면 두 에이전트가 각자의 대화를 유지한 채 질문과 검토 의견을 주고받습니다. 반대 방향도 같습니다. 복사·붙여넣기, 별도 서버, 추가 API 키, 메시지 DB가 없습니다.

지난 세션에서 무엇을 결정했는지도 되살려, 새 세션이나 다른 에이전트가 끊긴 지점부터 이어가게 합니다.

**다른 언어로 읽기:** [English](README.md) · 한국어

<!-- DEMO: assets/demo.gif를 여기에 넣습니다(30~45초, 5 MB 이하). 녹화 대본은 이 주석을 추가한 PR에 있습니다. -->

## 빠른 시작

AWITHI 플러그인 마켓플레이스인 [Woodstock](https://github.com/awithi-co/woodstock)을 통해 설치합니다.

**Claude Code**, CLI 안에서:

```text
/plugin marketplace add awithi-co/woodstock
/plugin install acdc@woodstock
```

**Codex**, 터미널에서:

```sh
codex plugin marketplace add awithi-co/woodstock
codex plugin add acdc@woodstock
```

평소처럼 양쪽 CLI를 열고 어느 쪽에든 “열린 Codex 세션과 이 설계를 검토해 줘”라고 요청합니다. 상대 세션만 한 번 확인하면 됩니다. 요청에서 고유한 세션을 지정했다면 추가 확인을 생략합니다. 최초 플러그인·훅·도구 신뢰는 각 CLI 정책을 따릅니다.

업데이트할 때는 Woodstock 마켓플레이스를 새로 고친 뒤 `acdc@woodstock`을 업데이트하거나 다시 설치하고 CLI를 다시 엽니다. 개발용 설치본(`acdc@acdc`)이 있다면 비활성화하여 ACDC 설치본 하나만 켜 둡니다.

## ACDC가 하는 일

| 스킬 | 기능 | 발동 예시 |
|------|------|-----------|
| `collaborate` | 실행 중인 CLI 세션을 찾고 상대를 한 번 확인한 뒤, 각 대화의 맥락을 유지하며 질문과 검토 의견을 교환합니다. | "이 설계 코덱스랑 같이 검토해줘" |
| `resume-codex-session` (Claude 측) / `resume-claude-session` (Codex 측) | 에이전트 간 인계: 이전 세션과 현재 레포 상태를 읽고, 구조화된 요약을 새 에이전트에게 넘겨서 마지막 몇 메시지를 그대로 되풀이하는 게 아니라 실제로 작업을 이어가게 합니다. | "api-refactor라는 codex 세션 이어받아줘" |
| `recall-session` | 자가 회상: 본인의 과거 세션을 이름이나 UUID로 조회. 무엇을 결정했고, 무엇이 바뀌었고, 어디서 끊겼는지 타임라인 요약. | "어제 한 api-refactor 세션 보여줘" |
| `recall-context` | 토픽 검색: 세션 간에서 어디서 그 얘기 했었는지 찾아냅니다 — 현재 세션의 compact 이전까지 포함해서. | "ACDC 네이밍 어디서 결정했지" |
| `okf-write` / `okf-distill` | 세션이 내린 결정을 세션보다 오래 남는 [Open Knowledge Format](OKF.ko.md) 번들로 기록합니다. | "api-refactor 세션을 지식 베이스로 정제해줘" |

에이전트당 6개 스킬이며 각 플러그인은 독립적으로 설치할 수 있습니다.

## 지원 환경

| 기능 | 지원 범위 |
|------|-----------|
| CLI 협업 | Linux와 macOS. Linux에서 Claude Code 2.1.314·Codex 0.166.0, macOS에서 Claude Code 2.1.317·Codex 0.166.0으로 검증했습니다. Windows는 지원하지 않습니다. |
| 회상, 인계, OKF | CLI와 Python 3가 실행되는 곳이면 동작합니다. |
| Claude 데스크톱 앱(로컬 Code 세션), Codex 앱 | 동작할 것으로 보며 메인테이너가 실제로 사용하고 있습니다. 데스크톱의 로컬 세션은 CLI와 같은 `~/.claude` 설정, 스킬, 플러그인을 읽고([Claude Code 문서](https://code.claude.com/docs/en/desktop)), Codex 앱은 app-server를 통해 CLI와 스레드를 공유합니다. 다만 위의 검증 범위에는 아직 포함하지 않았으므로, 사용해 보신 결과를 [이슈](https://github.com/awithi-co/acdc/issues)로 알려 주십시오. |
| 원격 Codex, Claude 데스크톱의 SSH·클라우드 세션 | 검증하지 않았습니다. |

## 요구사항

| 기능 | 필요한 것 | 네트워크 |
|------|-----------|----------|
| 회상, 인계 | Python 3 (표준 라이브러리만 사용) | 사용하지 않습니다. 세션 저장소는 읽기만 합니다. |
| CLI 협업 | PATH의 `python3`(3.11 이상), `uv` | 처음 `uv run`할 때 잠긴 의존성을 PyPI에서 내려받습니다. 메시지는 로컬 Unix 소켓으로만 오갑니다. |
| OKF 번들 검사기 | PATH의 [Node.js](https://nodejs.org) | 사용하지 않습니다. 검사기는 저장소에 포함되어 있습니다. |

## CLI 협업

업데이트된 플러그인을 설치하고 평소처럼 `claude`와 `codex`를 실행합니다. 한쪽에 협업을 요청하면 연결할 세션만 확인하며, 같은 상대와의 후속 대화에는 다시 묻지 않습니다. UUID 복사, Python 실행기, 포트 설정, Claude 채널 플래그는 기본 흐름에 필요하지 않습니다. 최초 플러그인 및 도구 신뢰 절차는 적용됩니다.

Linux의 Claude Code 2.1.314와 Codex 0.166.0에서 검증하였습니다. macOS에서도 Claude Code 2.1.317과 Codex 0.166.0의 연결을 검증하였습니다. 발견과 대기에는 모델을 호출하지 않으며, ACDC는 영구 메시지 DB를 만들지 않습니다. 자세한 수신 방식과 지원 범위는 [연결 안내](RELAY.md)를 참조하십시오. 데스크톱 앱은 [지원 환경](#지원-환경)을 참조하십시오.

## 동작 원리

회상·인계 스킬은 각각 두 개의 Python 헬퍼를 포함합니다:

- 이름, cwd 힌트, 최신성으로 로컬 세션 후보에 점수를 매기는 **finder**
- 트랜스크립트나 rollout JSONL에서 타임라인을 재구성하는 **범위 제한 summarizer**

**인계** 시에는 재구성된 상태를 현재 `git status`, 브랜치, 워크트리와 교차 검증한 후 요약을 만듭니다. 새 에이전트는 원본 트랜스크립트 내용이 아닌 이 인수인계를 기반으로 동작합니다.

**식별자 회상** 시에는 동일한 finder/summarizer 페어를 쓰되 레포 교차 검증은 생략합니다 (에이전트가 이미 자기 컨텍스트를 가지고 있으므로).

**토픽 검색** 시에는 `grep_recall.py` 헬퍼가 JSONL 파일(현재 세션 + 최근 파티션)을 스캔하여 매치된 segment를 주변 이벤트 컨텍스트와 함께 반환합니다.

**협업**은 각 CLI에서 작은 MCP 서버를 실행합니다. Claude는 번들된 백그라운드 훅으로 수신하고, Codex는 공유 데몬과 네이티브 큐를 사용합니다. 전달 방식과 신뢰 경계는 [RELAY.md](RELAY.md)를 참조하십시오.

## 세션 저장 구조

ACDC는 다음 경로들을 읽기만 하며, 쓰기는 하지 않습니다.

### Claude Code — `~/.claude/`

```
projects/<escaped-cwd>/<session-uuid>.jsonl   transcript (전체 이벤트 스트림)
sessions/<pid>.json                           live 세션 메타데이터 (name, cwd, status)
tasks/<session-uuid>/N.json                   구조화된 todos
history.jsonl                                 프롬프트 단위 로그
```

- 세션은 UUID로 식별됩니다. transcript 파일 이름이 `<uuid>.jsonl`이며, 상위 디렉토리는 원본 작업 디렉토리를 인코딩합니다 (슬래시가 대시로 치환됨).
- 세션 rename 이벤트는 transcript 내부에 `custom-title` 레코드로 들어갑니다. 실행 중인 세션은 `~/.claude/sessions/<pid>.json`을 통해 현재 이름을 노출합니다.
- 태스크는 별도 JSON 파일로 저장되며(`{id, subject, description, activeForm, status}`), todo 하나당 파일 하나입니다.

### Codex — `~/.codex/`

```
sessions/YYYY/MM/DD/rollout-<timestamp>-<uuid>.jsonl   rollout (이벤트 스트림, 진실의 원천)
session_index.jsonl                                    {id, thread_name, updated_at} 포인터 파일
shell_snapshots/<...>                                  세션별 shell 상태
history.jsonl                                          프롬프트 단위 로그
```

- 세션은 UUID로 식별됩니다. rollout 파일은 cwd가 아닌 날짜로 파티셔닝됩니다.
- `session_index.jsonl`은 이름 lookup을 빠르게 하기 위한 가속기입니다. 디스크의 모든 rollout이 들어있다고 보장되지 않으므로, rollout 트리가 진실의 원천(source of truth)입니다.
- Todo와 plan은 별도 파일이 아닙니다. rollout 안에 `function_call` 이벤트(`update_plan`, `TodoWrite`)로 인라인으로 들어갑니다.

## 프라이버시 & 제한사항

- ACDC는 회상·인계를 위해 로컬 세션 파일을 읽습니다. 선택한 맥락은 에이전트 대화에 들어가며 해당 제공자의 개인정보 정책을 따릅니다. 원본 트랜스크립트는 정제하거나 마스킹하지 않습니다.
- 각 플러그인은 자기 세션 저장소에 대한 로컬 파일시스템 접근 권한을 필요로 합니다 (인계 시에는 상대 에이전트 저장소까지).
- 세션 저장소 형식은 각 제품이 소유하므로, 큰 버전 변경이 있을 경우 파서 업데이트가 필요할 수 있습니다.
- 같은 이름에 여러 세션이 일치할 때는 스킬이 점수화된 후보를 보여주고 묻습니다.
- 원본 세션의 작업 디렉토리가 이동되거나 삭제된 경우, 레포 상태 검증은 파일시스템 체크로 폴백합니다.

## 기여

개발용 설치, 테스트, 사본 스크립트 규칙, 릴리스 절차는 [CONTRIBUTING.md](CONTRIBUTING.md)를 참조하십시오. 보안 문제는 [SECURITY.md](SECURITY.md)에 적힌 방법으로 알려 주십시오.

## 라이선스

MIT

---

ACDC는 [AWITHI](https://github.com/awithi-co) 패밀리 — *AI with AI* — 의 일부입니다. ACDC = **A**gent **C**ontext **D**elivery **C**hannel — AC ↔ DC, 컨텍스트는 양방향으로 흐릅니다.
