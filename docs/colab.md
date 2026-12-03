# Colab 준비·세션 운영·학습

세션 하나는 GPU 런타임 하나다. 그림·영상·세션 LLM·학습은 같은 세션을 차례로 쓰고,
필요한 모델은 작업 차례에 받는다. 세션은 GPU만 골라 열며 시작 때 모델·LLM은 받지 않는다.
바탕은 ComfyUI 최신·실행 인자 없음·VideoHelperSuite다.

## 한 번만 할 일

1. **Tailscale**
   - 로컬 PC 에 Tailscale 설치·로그인.
   - [Admin → Settings → Keys](https://login.tailscale.com/admin/settings/keys) 에서 인증 키 발급.
     **Ephemeral + Pre-approved** 권장 — 런타임이 사라지면 노드도 tailnet 에서 자동으로 빠진다.
     Reusable 로 만들면 세션마다 새로 발급하지 않아도 된다.
2. **Hugging Face** — 게이트 모델(`"auth": "hf"`)을 받는 묶음에서만 필요하다. 모델 페이지에서 라이선스에
   동의하고 읽기 토큰을 만든다. 현재 krea 묶음의 모델 3종은 비게이트라 필요 없다.
3. **Colab 보안 비밀(🔑)** — 노트북 왼쪽 🔑 패널에 추가하고 *노트북 액세스*를 켠다.

   | 이름 | 필수 | 값 |
   |---|---|---|
   | `TS_AUTHKEY` | ✅ | 1 의 인증 키 |
   | `HF_TOKEN` | 게이트 모델만 | 2 의 토큰 (krea는 불필요) |
   | `WM_APP_URL` | 자동 등록 시 | `http://<PC tailnet IP>:8765` |
   | `WM_APP_RUNTIME_TOKEN` | 자동 등록 시 | `world-maker token runtime` 출력값 |
   | `WM_SIDECAR_TOKEN` | | 사이드카 토큰을 고정하고 싶을 때 |

4. **Colab CLI (로컬 PC)** — 요금 확인·세션 시작용(학습 자료 전송은 사이드카). `uv tool install google-colab-cli` (또는 `pip install google-colab-cli`)
   후 터미널에서 `colab usage` 를 한 번 실행해 로그인한다 (주소 승인 → 코드 붙여 넣기, 토큰은
   `~/.config/colab-cli/token.json` 에 저장·자동 갱신). `colab auth` 는 런타임(VM) 쪽 인증이라 이 로그인이 아니다.
   앱은 CLI에 대화형 입력을 주지 않으므로 앱 안에서는 로그인되지 않는다
   (실행 파일 경로는 `$WORLD_MAKER_COLAB_CLI` 로 바꿀 수 있음).
5. 수동 실행은 `world-maker notebook`으로 `colab/world_maker_runtime.ipynb` 하나를 만들어 Colab에 업로드한다.
   `--build`는 없다. 생성 파일은 git이 무시하며 Colab의 "GitHub에서 열기"가 아닌 파일 업로드를 쓴다.
   기본 A100이며 다른 GPU는 Colab 런타임 유형과 노트북 설정 셀의 GPU를 함께 맞춘다. CLI로 띄울 때는 노트북이 필요 없다.
   수동 A100 재접속은 최대 3회, 그래도 안 되면 중단하고 보고한다. 수동 노트북은 GPU 경주를 하지 않는다.

## 세션과 작업의 흐름

1. 로컬에서 `world-maker serve --bind tailnet`을 띄운다. 자동 등록을 쓰지 않으면 serve만으로도 된다.
2. UI·API에서 작업을 접수한다. 워커가 차례에 필요한 GPU가 맞는 최근 세션을 고른다.
   활성·사이드카 있음·열린 종료 없음·직접 사용 아님인 세션만 자동 선택한다.
   GPU는 워크플로 gpu(없으면 A100, smoke-txt2img는 L4), 세션 LLM은 A100, 학습은 조건의 gpu다.
   session_id를 지정하면 그 세션만 쓰고 직접 사용 중에는 기다린다. 닫힘·열린 종료는 접수 때 거절한다.
3. 맞는 세션이 없으면 작업의 명령자로 session.start {gpu}를 접수한다. 같은 GPU의 열린 시작에 합류하고
   다른 GPU 시작이 있으면 끝날 때까지 기다린다. 시작 실패·취소는 기다리던 작업도 그 이유로 실패시킨다.
   UI에서 GPU(기본 A100)만 골라 직접 열 수도 있다. 이전 이미지 세션의 첫 준비 관찰은 ComfyUI 클론 + 모델 ~19GB로 약 15분이다.
   현재는 시작 때가 아닌 작업 때 모델을 받으므로 이 관찰을 새 세션 시작 시간 보장으로 쓰지 않는다.
4. 노트북은 WM_APP_URL·WM_APP_RUNTIME_TOKEN이 있으면 자동 등록하고 없으면 JSON을 직접 등록에 붙인다.
   JSON은 name·comfy_url·sidecar_url·sidecar_token·실제 gpu다. 토큰이 있으니 저장하는 노트북의 출력은 지운다.
   같은 주소·같은 토큰으로 다시 등록하면 기록을 갱신하고 직접 사용 표시는 유지한다.
5. gen 줄 하나에서 그림·영상·세션 LLM·학습·모델 바꾸기가 세션 수와 무관하게 하나씩 돈다.
   외부 API·로컬 명령의 prompt.write는 prompt 줄에서 그림과 동시에 돈다. 공장·파이프라인·제어·시작 줄은 따로다.
   순서는 세션 선택 → GPU 넘기기 → 필요한 전체 목록 갖추기 → 실행이다.
6. 더 쓸 일이 없으면 세션 종료를 요청하고 결과를 확인한다. 곧 이어 쓸 세션은 유휴 기한(보통 10분) 동안 재사용한다.
   직접 사용 표시 세션은 사용자 차례라 에이전트가 종료하지 않고 사용자에게 요청한다.
   카드에는 실제 GPU·있는 묶음·받는 중인 묶음·모델 바꾸기가 보이며 45분부터 상태를 보고한다.

### 모델 갖추기와 바꾸기

묶음 정본은 `colab/models.json` 하나이며 `GET /models`의 gpus·bundles에서 읽는다.
krea, h3-image, h3-video, wan-video, smoke, qwen-llm이 있고 같은 dest는 같은 파일이다.
그림·A/B는 렌더한 모든 그래프의 문자열 중 목록 파일 이름과 같은 것 전체를 요청한다.
lora 파라미터는 PC 파일로 올리며 목록 loras 이름과 겹치면 접수 거절한다. PC LoKr는 목록에 넣지 않는다.
세션 LLM은 prompts/models.json의 bundle(qwen-llm)을 갖춘다. 세션이 없어도 모델을 고를 수 있다.

**모델 바꾸기**는 `session.change_models {session_id, bundles}`다. user·agent가 게이트 없이 gen 줄에 접수한다.
LLM이 든 묶음이면 LLM으로 먼저 GPU를 넘긴다. ComfyUI 인식 재확인·30초 대기는 없다.

받기 요청은 목록을 교체한다. 있는 항목도 포함한 전체 목록을 보내 최근 사용으로 남긴다.
있는 것은 다시 안 받고, 진행 중인 요청 항목은 이어 받으며 빠진 항목은 멈춘다. 409는 없다.
Drive 복사·URL 모두 .part에 쓴 뒤 sha256(있을 때) 검사에 통과해야 최종 이름이 생긴다.
Drive 해시가 다르면 버리고 URL로 받는다. 최종 파일·Ollama 목록이면 있음이고 항목별 오류면 실패한다.
둘 다 없이 1시간이면 남은 항목과 함께 실패한다. 받는 동안 사이드카 상태를 120초 연속 못 읽으면 실패하고, 그보다 짧은 연결 오류는 다시 본다. 성공하지 못하고 끝나면 빈 목록을 보내 받기를 멈춘다.

공간이 모자랄 때만 런타임이 받은 요청 밖 파일을 오래 안 쓴 순서로 지운다.
요청 파일·PC LoKr·LLM·학습 자료는 지우지 않는다. 그래도 모자라면 필요·남은 GB를 담아 해당 항목만 실패한다.

### GPU 넘기기와 직접 사용

ComfyUI·Ollama·학습 가운데 GPU 프로세스는 하나만 쓴다. 사이드카가 다른 프로세스의 종료를 확인하고
요청 서버를 띄워 응답을 확인한다. 120초 안에 안 되면 이유로 실패한다. /free 200·메모리 수치·/api/ps는 종료 근거가 아니다.
ComfyUI 종료는 그 안에 남은 취소 prompt도 끝낸다. 파일 받기는 GPU를 쓰지 않아 넘기기가 없다.

사용자 **ComfyUI 열기**는 직접 사용 표시와 ComfyUI 넘기기를 요청하고 응답한 뒤 탭 주소를 연다.
실패는 세션 카드에 보인다. 활성이고 열린 종료·running 작업이 없어야 표시를 켤 수 있다.
직접 사용 중에는 자동 선택에서 빠지고 그 세션을 지정한 작업은 표시 해제를 기다린다.
**직접 사용 끝**은 표시를 지우며 그 시각부터 10분 규칙을 쓴다. 표시는 user·agent가 바꾸고 재등록·서버 재시작에도 남는다.
다시 누를 때마다 direct_use_at이 갱신된다. 카드의 `직접 사용 중 · 유휴 N분 뒤 종료`는 기한이지 남은 시간이 아니다.
주소를 붙여 넣거나 탭을 열어 두는 것만으로는 사용 표시가 생기지 않는다.

### 유휴 자동 종료와 종료 요금

Monitor가 기본 15초마다 판정한다. 기한은 표시 없으면 600초, 있으면 3600초이며 World.idle_limit이 정한다.
묶인 작업이 있는 세션만 보호한다: 끝나지 않은 작업의 기록·명령 session_id 및 끝나지 않은 부모 runtime.child의 자식 session_id다.
다른 세션의 작업·세션 미정 대기는 보호하지 않고 모델 준비 상태로도 따로 건너뛰지 않는다.
사이드카 없는 세션은 자동 종료 대상이 아니다. 마지막 활동은 세션·그 세션의 끝난 작업 updated_at,
GPU 사용률 10% 이상을 읽은 시각, 감시자 생성 시각 중 가장 늦은 값이다. 서버 재시작 뒤에도 기한을 기다린다.

종료는 UI 또는 POST /sessions/:id/stop → session.stop → 사이드카 해제 → 사이드카 무응답(없는 세션만 ComfyUI)
확인 → stopped → colab usage 확인이다. ComfyUI가 꺼져 있어도 사이드카가 응답하면 살아 있다.
0/hr·활성 런타임 0이어야 billing_verified true다. 읽지 못하면 false와 이유로 성공한다.
기한 뒤 계정 활성 수가 다른 응답 세션·준비 중 시작의 소유 수로 설명되면 false·메모와 other_active_sessions·other_runtime_jobs로 성공한다.
설명되지 않는 과금 지속은 실패한다. 실패·요금 미확인은 사용자에게 알리고 Colab 리소스 화면에서 확인한다.
서버 유휴 종료는 created_by server이고 로그에 이유·마지막 활동·지난 분을 남긴다. agent는 직접 사용 중 세션 종료를 요청할 수 없다.

착륙 뒤 사용자가 실제 Colab에서 직접 사용 표시·10분 유지·표시 해제 뒤 10분 종료와 요금 0/hr을 확인한다.
유휴 A100 사용률이 10% 미만인지도 확인한다(10%는 측정 없이 고른 시작값). 휴대폰 폭의 카드 버튼·GPU 넘기기 실패 표시도 본다.
실제 세션·화면 확인은 아직 하지 않았다. 자료는 카드와 종료 작업 로그다.

## CLI와 시작 작업

```
world-maker colab up [--gpu G]
world-maker colab stop --name <런타임 이름>
world-maker notebook
```

up은 떠 있는 서버에 사용자 토큰으로 session.start를 접수하고 작업 로그를 보여 준다. 서버가 없으면 그 이유로 끝낸다.
터미널은 colab new를 부르지 않는다. stop --name은 비상 해제이며 실행 후 colab usage·리소스 화면에서 직접 확인한다.
Tailscale 키는 데이터 디렉터리 ts_authkey.secret, 게이트 모델 토큰은 hf_token.secret에 둔다. TS_AUTHKEY·HF_TOKEN 환경 변수가 우선이다.
키는 최대 90일이면 만료하므로 그때 바꾼다(Reusable·Ephemeral, 기기 승인 기능이 켜졌을 때 Pre-approved).

세션을 만드는 길은 session.start 하나다. H100·G4·A100 가운데 하나를 요청하면 셋을 동시에 요청한다(경주, 우선순위 H100 > G4 > A100). 처음 잡힌 뒤 15초 안에 함께 잡힌 것 중 우선순위가 높은 하나만 남기고 나머지는 해제한다. 진행 중인 colab new는 죽이지 않고 끝나는 대로 해제한다. 런타임 이름은 wm-<작업 id>-<gpu 소문자>다.
앞 세트의 colab new가 끝나기 전이라도 설정 간격(기본 300초)마다 새 세트를 겹쳐 보낸다(동시 3세트까지, 둘째 세트부터 이름 wm-<작업 id>-<k>-<gpu 소문자>). 잡히면 새 세트를 멈추고 나머지 세트는 끝나는 대로 해제한다. 횟수 한도는 없다. L4·T4는 경주 없이 그 GPU 하나만 요청한다. 취소·서버 종료를 확인한다.
확보 뒤 업로드·전달·준비·등록 실패는 해제를 시도하고 끝내며 새 런타임을 요청하지 않는다. 실패 작업도 자동 재접수하지 않는다.
런타임 이름은 wm- + 시작 작업 id를 소문자·숫자·-로 바꾼 것이다. CLI·로그·tailnet 호스트가 같은 이름이고
host가 이 이름인 활성 세션만 자기 등록이다. waiting 재개도 같고 다른 먼저 등록된 세션을 잡지 않는다.
로그는 `<데이터 디렉터리>/colab-cli/<런타임 이름>.log`다.

전달마다 /content/wm_delivered/<전달 이름> 표식을 만들고 서버가 colab ls로 5초마다(조회 15초 제한) 확인한다.
45초 안에 닿지 않거나 그전에 exec가 끝나면 같은 런타임에 최대 3번 다시 보낸다(첫 포함 4번, 생성·업로드 반복 없음).
앞 전달의 늦은 표식도 인정한다. 닿은 뒤에는 등록·해당 wm-failed 줄·1800초 등록 기한·취소·서버 종료로만 끝낸다.
exec 종료·조회 실패·실패 줄 없음에서 성공·생존을 추정하지 않는다.
등록에 성공해도 마지막 exec는 죽이지 않는다: 커널 stdout이 tailnet과 별개 통로(Colab 프록시)로 `colab-cli/<런타임 이름>.log`에
계속 들어온다. 런타임은 stdout이 60초 넘게 조용할 때만 heartbeat 한 줄을 찍는다(파일 heartbeat는 30초마다 그대로).
exec만 `colab/cli_patch`를 PYTHONPATH에 얹어 띄운다: CLI가 쓰는 jupyter_kernel_client(0.9.0)는 websocket이 끊기면 재연결하지 않고 출력 없이 --timeout까지 멈추므로, 5초 뒤 재연결하고 닫히면 exec가 끝나게 고친다(상위가 고치면 지운다).
세션 probe가 끊김(session.lost)을 보면 `colab download`(tailnet과 별개인 Jupyter contents API)로 wm-heartbeat.log·comfy.log·tailscaled.log를 `colab-cli/<런타임 이름>.lost-<시각>/`에 받고 `session.lost_logs` 이벤트(vm_reachable)를 남긴다 — 하나라도 받으면 VM은 살아 있고 tailnet만 끊긴 것이다(세션마다 120초에 한 번).
creating 재개는 남았을 런타임 해제부터,
waiting 재개는 생성·업로드·exec 없이 자기 host 등록 대기부터다. cu_start는 시작의 첫 colab new 직전 colab usage 한 번으로 읽고(못 읽으면 null) 재시도·재개에도 그 값을 보존한다.

CLI 운영 참고(google-colab-cli 0.7.5 기준): 앱은 커널 연결에 REQUEST_TIMEOUT=30을 준다. 커널 실행·연결이 있어야 런타임이 유지되며
대기를 별도 프로세스로 빼면 회수된다. Windows는 공식 지원 대상이 아니지만 new·upload·exec는 기존 동작을 확인했다.
CLI 상태는 런타임마다 `<데이터 디렉터리>/colab-cli/<런타임 이름>.state.json`(경주의 동시 colab new가 한 파일을 덮어쓰지 않게)에 두므로 colab을 직접 칠 때는 --config로 그 파일을 지정한다.
최대 수명은 Colab 요금제를 따른다(Pro 약 12시간, Pro+ 24시간). CLI 프록시 토큰은 1시간짜리지만 0.7.4+는 명령마다 갱신한다.
오래 붙어 있는 repl/console/ssh는 갱신하지 않는다.

### 설정

GET·PUT /settings는 user·agent가 쓴다(runtime은 모두 403).
`gpu_retry_wait`는 불리언 아닌 수 60~3600초(기본 300)다. gpu_race·race_grace·idle_stop_after는 spec/api.md를 따른다.
PUT은 담은 키만 바꾸고 모르는 키·잘못된 값은 400이다. settings.json에 없는 키는 기본값이다.
admit 안에서 파일을 원자적으로 쓴 뒤 실행 중 값을 바꾸고 실패면 그대로다. 잘못된 파일은 경로·이유를 담아 서버 시작을 막는다.
제어판 세션 추가에서 분 단위 간격을 바꾸며 간격 변경은 다음 시작 대기부터 적용된다.

동시 세션 상한은 2026-11-28에 없앴다 — 상한이 없으면 다른 GPU 작업은 세션을 하나 더 열고, 쓰지 않는 세션은 유휴 자동 종료로 닫힌다.
시작은 세션 수를 세지 않고 바로 GPU를 요청한다. 예전 settings.json의 `session_limit`은 읽을 때 버리고 다음 저장에서 빠진다.
세션이 없으면 기다리기만 하는 대신 작업이 필요한 세션을 연다.

## 학습 운영

- kiln.bake는 지금 팩 버전·레지스트리에서 감사 ok인 S5 확정 팩을 받는다. user·agent 모두 게이트 없이 접수·취소하며 열린 학습은 하나다.
  기본 모델은 Qwen/Qwen3-8B, GPU A100이며 Qwen2.5-7B-Instruct와 Qwen3-14B도 허용한다. GET /kiln/profile에서 선택한다.
  모델별 학습 설정은 colab/kiln.json 한 곳이다. params는 pack·model?·gpu?·resume?·session_id?다.
- 차례에 맞는 세션을 선택·필요하면 연 뒤 학습으로 GPU를 넘긴다. 코드·채점 모듈·작업 파일·앞 어댑터(있을 때)를
  사이드카로 /content/kiln/<작업 id>/에 올려 SHA-256을 대조한다. 노트북으로 등록한 세션도 같다.
  사이드카가 기본 Python으로 kiln_train.py를 작업 경로 인자와 함께 실행한다. unsloth를 import할 수 없으면 설치하고 기반 모델을 받는다.
- 빌드는 <팩>/dataset-build/<버전>/에 남긴다. 원본 변경은 실행 전에 거절한다. GPU 확인 → 어댑터 검증(이어 학습) → 설치 → 로드 →
  기준선 평가 → 학습 → 어댑터 평가 → 저장이다. 채점은 PC scoring.py 한 벌이다. 학습 시간 상한은 없다.
- 60초마다 사이드카에서 이 작업 프로세스 종료·done/error/결과 없음을 기다린다. 종료와 결과 없음은 종료 코드를 담아 실패한다.
  연속 3번 상태를 못 읽으면 실패하고, 내려받기 실패도 GONE_AFTER(3)번 kiln_poll 안에서 재시도한다.
  results.json·adapter.tar 크기·SHA-256을 대조하고 점수를 재계산해 판정·리포트·런을 등록한다. 앞 회차 폴더는 읽지 않는다.
  자료 올리기·결과 내려받기의 진행 중 HTTP 대기도 취소·서버 종료를 확인해 요청과 연결을 닫는다. 중단은 회수 재시도로 넘기지 않는다.
- 실패·취소·서버 종료 때는 그 학습 프로세스 종료를 요청한다. 학습은 colab 명령·별도 런타임·GPU 재시도·끝 해제가 없다.
  세션은 활성으로 남는다. 재개 train·collect는 기록된 세션의 상태와 무관하게 종료 요청 후 다시 접수 안내로 실패한다.
  collected는 세션 없이 PC 자료로 마친다. 원격 종료 요청이 닿지 않으면 로그만 남긴다.
- cu_start·cu_end는 학습 시작 전·회수 뒤 계정 잔액(못 읽으면 null)이다. cu_used에는 다른 런타임 사용분이 섞일 수 있다.
  메타·결과에는 attempts·billing_verified·요금 확인 필드가 없다. 학습 끝에 요금 0/hr을 기다리지 않는다.
- 이름 테스트 불합격은 작업 성공(pass false), 점수 무결성 불일치도 런을 남기는 성공(verified false·pass null)이다.
  전송 검증 실패면 작업 실패·런 미등록이다. 런은 <팩>/runs/<작업 id>/의 meta·results·scoring-groups·integrity·report·adapter다.
  팩 원본·버전은 바꾸지 않으며 어댑터 서빙 API는 없다. 결과 파일·매니페스트를 받아 SHA-256을 대조한다.

### 이어 학습과 파이프라인

- resume은 지금 팩 버전·같은 모델·verified true·pass false인 마지막 런이다. 처음 round 1·resume null,
  이후 앞 round+1·resumed_from을 남긴다. 앞 런 파일은 바꾸지 않는다. 로컬 어댑터 크기·해시와 원격 tar의 adapter/ 경계를 검증한다.
  기준선은 회차마다 다시 평가하고 결과 resume_sha256에 앞 해시를 남긴다. 모델별 resume_epochs 4는 미측정 시작값이다.
- 파이프라인은 slots·world·pack 중 하나와 through character|bake로 접수한다. pipeline 줄에서 생성·감사·학습 자식을 차례로 기다린다.
  캐릭터까지는 S5 확정·stale 없음, 학습까지는 지금 팩 버전의 합격 런이다. 기존 원본·사람이 고친 항목은 덮지 않는다.
  생성은 기본 3번, 질문·답은 저장 0개 3연속(진전 시 초기화), 감사 수정은 실행당 3번이다. 자식 실행 실패는 재접수하지 않는다.
- 학습 불합격이면 자동 2번 더(처음 포함 3회차) 학습한다. 자동 한도는 직접 kiln.bake 한 회차와 별개다.
  판정 없음은 멈추고 모델이 다르거나 팩 버전이 바뀌면 처음 학습한다. 다른 열린 학습이 있으면 기다린다.
- 자식이 도는 동안 자식 기록이, 종료 뒤 소비 전까지 부모 runtime.child가 세션을 묶는다. 소비와 같은 기록 갱신에서
  자식 session_id를 부모에 기록하고 다음 회차에 활성 세션이면 전달해 같은 세션을 끊김 없이 쓴다. 재시작에도 유지된다.
- GET /pipeline과 탭에서 단계·판정/회차·멈춘 이유·근거 로그를 본다. 이어 가기는 같은 목표·모델·GPU로 새 실행을 접수해 남은 일만 한다.
  취소는 열린 자식도 취소하고 서버 종료는 실패로 남되 queued 자식은 취소하지 않는다. 같은 실패를 무작정 반복 접수하지 않는다.
  회차 안 중간 저장·이어받기, 여러 실행 동시 진행, 영상·시뮬레이션 정지점은 없다.

### 착륙 뒤 실제 확인 (사용자)

자동 테스트는 가짜 생성 백엔드·사이드카·Colab을 쓴다. 비용이 나가는 실제 실행은 구현자·검토자가 하지 않는다.
사용자가 새 캐릭터 하나를 학습까지 보내 자동 생성·감사, 질문·답 수, 큰 어댑터 전송, 실제 이어 학습·지원 모델 A100 적재,
회차 시간·CU·크기·판정 개선, 화면·취소 뒤 이어 가기를 본다. h3-image가 인자 없이 도는지, unsloth와 ComfyUI 충돌 여부,
학습 캐시와 모델 파일의 공존 공간, ComfyUI 재시작 시간도 확인한다. 이들은 아직 미검증이며 측정 전 숫자로 추정하지 않는다.
근거는 작업 로그·runs/<런>/meta.json·report.md·화면이다.

## 네트워크 구조

- tailscaled 는 userspace networking + 메모리 상태로 뜬다. 런타임이 사라지면 흔적이 없다.
- userspace 모드는 노드의 tailnet IP 로 들어온 TCP 를 `127.0.0.1` 의 같은 포트로 넘긴다.
  그래서 ComfyUI(8188)·사이드카(8189)는 루프백에만 바인딩되고, 공인 인터넷이나 Colab 프록시로는
  노출되지 않는다.
- 사이드카는 Bearer 토큰을 요구한다. 원격 파일 SHA-256(output/input/loras/kiln), LoKr·학습 자료 전송,
  모델 받기 목록 교체, GPU 프로세스 넘기기, 작업별 학습 시작·종료·결과 보고, 런타임 해제를 맡는다.

## 검증 규칙이 코드에서 어떻게 지켜지나

| 운영 규칙 | 구현 |
|---|---|
| 입력 대체는 최악의 실패 | 입력은 `input:<sha256>` 로만 참조. 업로드 직전 로컬 파일 SHA-256 재계산·대조, 업로드 후 원격 SHA-256 대조 |
| 결과 = 파일 + SHA-256 | `/view` 로 받은 파일의 로컬 SHA-256 과 사이드카의 원격 SHA-256 을 대조, 불일치 시 작업 실패. 로컬 이름은 앱이 만들고 원격 이름은 `remote` 메타데이터. 매니페스트는 `GET /jobs/:id/manifest` |
| LoKr 는 같은 파일이어야 함 | 원격 SHA-256 이 다르거나 없으면 업로드, 업로드 결과 SHA-256 재확인 |
| 한 번에 변수 하나 | `gen.ab` 는 축(axis) 하나와 값 목록만 받는다. 축을 `values` 에 넣으면 거부 |
| 조용한 다운그레이드 금지 | 필요한 GPU가 실제 세션 gpu에 포함되어야 선택. 시작 할당 실패는 설정 간격으로 다시 요청 |
| 종료는 접수 즉시 | session.stop은 게이트 없음. 직접 사용 중 agent 요청은 사용자에게 넘김 |
| 종료 = 요금 0/hr 확인까지 | session.stop은 계정 요금 확인. 학습은 세션을 유지하고 끝에 해제·0/hr 확인 없음 |

사이드카 없는 세션은 자동 선택하지 않는다. 런타임 생존은 사이드카 응답으로 보며 없는 경우만 ComfyUI를 쓴다.

## 모델 목록 고치기

`colab/models.json`의 묶음별 files(dest/url/sha256?/auth?/drive?)·llm을 고친다.
dest는 ComfyUI models/ 아래이며 같은 파일은 같은 dest·받는 곳을 쓴다. PC LoKr는 목록에 넣지 않는다.
ComfyUI·커스텀 노드 바탕은 고정이며 모델 변경에 노트북 생성·commit은 필요 없다.

## 워크플로 템플릿 추가

1. ComfyUI 에서 워크플로를 만들고 **Save (API Format)** 으로 내보낸다.
2. `workflows/<이름>.json` 에 `{"name", "description", "params", "graph", "gpu"?}` 로 감싼다.
   `params` 는 이름 → `{node, input, type, default}`. type 은 `text|int|float|choice|image|lora`.
3. 선택 노드(LoKr 로더 등)는 `"optional": true, "bypass_input": "model"` 을 주면, 값이 비었을 때
   그 노드를 빼고 연결을 이어 붙인다. 형식 상세는 `server/world_maker/workflows.py` 맨 위.
4. 포즈 제어는 `image` 파라미터(포즈 이미지)를 가진 템플릿으로 표현한다.
