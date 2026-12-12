# Kiln v2 — Unattended LLM Fine-Tuning & Evaluation Pipeline

[![CI](https://github.com/almightie0214/world-maker/actions/workflows/ci.yml/badge.svg)](https://github.com/almightie0214/world-maker/actions/workflows/ci.yml)

데이터 감사부터 LLM 학습·평가·배포 파일 회수까지 자동화하는 로컬 제어판입니다.
Python/FastAPI 작업 큐가 Colab GPU 런타임을 제어하고, React/TypeScript UI에서 진행 상태와 결과를 확인합니다.
기본 학습 모델은 **Qwen/Qwen3-8B**이며, 공개 저장소에는 일반 용도의 모델 설정과 SFW 예제만 포함합니다.

## Training & Evaluation

```text
Data Pack & S5 Audit
  → SFT: response-only loss masking · stratified validation split · EarlyStopping
  → Failure-Driven DPO / ORPO
  → Catastrophic Forgetting: 8-probe regression guard
  → 2-stage Blind LLM-as-a-Judge
  → GGUF / Ollama export
  → In-app download & character test chat (Ollama)
```

- **데이터 품질**: 정본·평가 항목·학습 데이터를 팩으로 관리하고 S5 감사를 통과한 버전을 학습에 사용합니다.
- **SFT**: 응답 토큰에만 loss를 적용하고, 계층화된 검증 분할과 조기 종료로 과적합을 감시합니다.
- **선호 학습**: 실패 사례에서 preference pair를 구성해 DPO 또는 ORPO를 실행합니다. DPO는 활성 어댑터만 저장합니다.
- **회귀 방지**: 일반 능력 8개 probe로 학습 전후를 비교해 catastrophic forgetting을 감지합니다.
- **블라인드 평가**: 결정론적 A/B 위치 교환 후 사실성·페르소나·경계 준수·자연스러움의 4축 rubric과 승패를 집계합니다.
- **배포**: GGUF shard를 `llama-gguf-split`으로 자동 병합하고, Qwen3 non-thinking 템플릿을 담은 Ollama Modelfile을 생성합니다.
- **받기·대화 테스트**: 학습 런 표에서 어댑터·GGUF·Modelfile을 바로 받고, 내보낸 GGUF를 서버 쪽 Ollama(`WORLD_MAKER_OLLAMA_URL`, 기본 `http://127.0.0.1:11434`)에 올려 캐릭터와 대화해 볼 수 있습니다.

모델·GPU·학습 기본값의 정본은 [`colab/kiln.json`](colab/kiln.json)입니다.
`Qwen/Qwen2.5-7B-Instruct`, `Qwen/Qwen3-8B`, `Qwen/Qwen3-14B`를 지원하며 기본 GPU는 A100입니다.

## Artifact Store Transport

학습 산출물은 교체 가능한 전송 경로로 회수하고, 크기와 SHA-256을 검증한 뒤 게시합니다.

| 경로 | 구현 |
| --- | --- |
| `sidecar` | 8-stream HTTP Range 병렬 다운로드 |
| `drive` | Google Drive 전송, 학습 전 mount 상태 검사 |
| `s3` | AWS SigV4 presigned S3/R2 multipart, 최대 75 GiB, 실패 시 abort cleanup |
| `hf` | Private Hugging Face Hub를 통한 산출물 저장·회수 |

S3/R2 경로는 **Zero-Credential 런타임** 방식입니다. 서버가 서명 URL을 발급하므로 GPU 런타임에
장기 AWS 자격 증명을 전달하지 않습니다. LoRA는 `bf16`으로 저장하며, 같은 세션에서 원격 SHA-256이 일치하면 재전송을 건너뜁니다.

## Measured Qwen3-8B Results

개발 과정에서 동일 평가셋(30문항, 재현·적용·경계)으로 측정한 대표 실행 결과입니다.
기준선(Base)은 매 질의마다 1,981토큰 정본 문서를 시스템 프롬프트로 함께 입력한 Qwen3-8B이고, 어댑터(Adapter)는 정본 없이 68토큰 질의만으로 추론했습니다.
*(아래 수치는 프로젝트 작성자의 Colab GPU 실행 기록이며, 공개 저장소에는 해당 실행의 원본 로그·데이터가 포함되어 있지 않아 CI가 재측정하는 벤치마크는 아닙니다.)*

| 지표 | 이전 → 이후 | 변화 |
| --- | --- | --- |
| 입력 토큰 (Base 정본 포함 vs Adapter) | 1,981 → 68 | **-96.6%** |
| Blind LLM-as-a-Judge 승률 (v1 100건 → v2 298건) | 23.3% → **56.7%** | **+33.4%p** (Base 대비 우위) |
| Judge 4축 루브릭 (v2 SFT, Base 대비) | 경계 **+0.933** · 자연스러움 **+0.500** · 페르소나 **+0.334** | 3축 Base 상회 |
| DPO v2 키워드 `v2` / 경계 체크리스트 | 0.358 → **0.439** / 0.167 → **0.367** | 기준선(0.435) 상회 · 경계 2.2× |
| 응답 지연 (Base vs Adapter) | 1,877 ms → 1,228 ms | **-34.6%** |
| 의도하지 않은 CJK 혼입 | 2 → 0 | 제거 |
| 병렬 Range 전송 시간 (186 MB 기준) | 21m44s → 4m19s | **5.0×** 속도 향상 |
| 어댑터 크기 (DPO active-only + `bf16`) | 360 MB → 186 MB → **98.8 MB** | **-72.6%** |
| L4 학습 비용 (SFT v2 / DPO v2) | 4.42 CU (A100) → **0.91 CU / 0.68 CU (L4)** | 저비용 재현 |

성능은 모델·데이터·GPU·네트워크 조건에 따라 달라집니다.

## Architecture

```text
React / TypeScript / Vite
          │ authenticated API + events
FastAPI ─ job queue ─ worker ─ pack / run / artifact stores
          │ Tailscale
Colab sidecar ─ SFT / DPO / ORPO ─ evaluation ─ GGUF export
          └ ComfyUI image / video workflows
```

| 위치 | 책임 |
| --- | --- |
| `server/world_maker/kiln/` | 데이터 빌드, 학습 프로필, 평가, 전송, 내보내기 |
| `server/world_maker/kinds/` | 작업 종류별 실행과 상태 관리 |
| `colab/` | GPU 런타임, 학습·내보내기 스크립트, 모델 카탈로그 |
| `web/` | 작업·팩·세션·생성 결과 UI |
| `presets/`, `workflows/` | SFW 예제와 ComfyUI 그래프 |
| `tests/` | API·작업·런타임·전송·학습 회귀 테스트 |

## Quickstart

Python **3.12**, Node.js **22.12 이상**과 npm을 준비합니다. 저장소 루트에서 실행합니다.

```bash
python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1

python -m pip install -e ".[dev]"
npm --prefix web ci
npm --prefix web run build
world-maker serve
```

서버가 출력하는 인증 토큰 포함 UI 주소를 엽니다. 기본 주소는 `127.0.0.1:8765`입니다.
`serve`는 소스 변경 시 화면을 자동 빌드하며, 앱 상태는 `.world-maker/`에 저장합니다.
GPU 학습·이미지 생성에는 별도의 Colab 세션과 Tailscale 연결이 필요합니다.
자동 세션 시작에 필요한 Colab CLI 설치·인증은 [Colab 설정](docs/colab.md)을 따릅니다.

```bash
world-maker serve --bind tailnet
```

## Verification

가상환경을 활성화한 뒤 **이 저장소 루트**에서 실행합니다. import 경로가 다른 checkout을 가리키지 않는지 먼저 확인합니다.

```bash
python -c "import world_maker; print(world_maker.__file__)"
pytest -q
cd web
npm ci
npm test -- --maxWorkers=2
npm run build
```

[GitHub Actions](.github/workflows/ci.yml)는 `main` push와 pull request에서 Python 3.12 백엔드 테스트,
학습·내보내기·scoring 스크립트의 순수 ASCII 검사, Node 22 프런트엔드 테스트와 빌드를 실행합니다.
테스트는 GPU·유료 세션 없이 실행하며, 실제 GPU 학습 품질과 외부 서비스 연결은 별도 실행 검증 대상입니다.

## Documentation

- [API 계약](spec/api.md) · [팩과 학습 설계](spec/factory.md)
- [Colab 설정](docs/colab.md) · [운영 안내](docs/ops.md)
- [Kiln 학습 흐름](docs/wiki/kiln-bake-overview.md) · [기술 위키](docs/wiki/index.md)
- [SFW 예제 사용법](presets/README.md)
