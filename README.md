# story-voice

* 슬로건: Your voice. Their stories.
* 한줄: 녹음한 목소리로 만든 이야기를 언제 어디서나 들을 수 있는 서비스
* 영문: Stories narrated in your recorded voice — listen anytime, anywhere
* 방식: voice cloning. 짧은 목소리 샘플로 이야기 전체를 읽게 한다.
* 실행: 로컬 모델. Mac Mini M2에서 MLX로 돌린다.
* 모델: Qwen3-TTS 12Hz Base. 한국어와 짧은 샘플 클로닝을 지원하고, 라이선스는 Apache 2.0이다.

## 지금 단계

검증을 통과했어요. 이제 **얇은 제품** — 목소리 하나, 이야기 몇 편, 재생 버튼 — 을 Mac mini에서 돌립니다. 계정·결제·추가 콘텐츠는 그다음입니다.

## 빠른 시작 (Mac mini)

아래는 **한 번만** 하는 설정과, **이야기마다** 하는 생성, **재생할 때마다** 켜는 서버 순서입니다.

### 1. 도구 설치

```bash
# Homebrew
brew install ffmpeg uv

cd story-voice
uv venv --python 3.12
source .venv/bin/activate
uv pip install -r requirements-mlx.txt
```

### 2. 목소리 녹음 준비

녹음 대본: [`content/record_script.txt`](content/record_script.txt). 자세한 팁은 [`content/recording_guide.md`](content/recording_guide.md).

웹 **목소리** 탭: 녹음/업로드 → **받아쓰기 확인**(서버가 Qwen3-ASR로 인식) → 받아쓰기를 고친 뒤 **이 목소리로 저장**. 확인 전에는 기존 목소리가 바뀌지 않습니다. 저장 시 `reference.wav`(24kHz mono)와 **확인한** `reference.txt`가 함께 들어가고, 이전 참조는 `data/voice/history/`에 백업됩니다. 녹음 **5–40초**, 업로드 **8MB** 이하. 받아쓰기 길이는 녹음 시간과 맞아야 합니다(대략 **2–11자/초**). 이야기 **생성 중**에는 받아쓰기 확인이 잠시 거절됩니다(ASR는 별도 프로세스, TTS와 동시에 MLX를 쓰지 않음).

CLI로 직접 넣을 때:

```bash
mkdir -p data/voice
ffmpeg -i ~/Downloads/parent_sample.m4a -ar 24000 -ac 1 data/voice/reference.wav
# reference.txt 에 녹음과 똑같은 받아쓰기 저장
```

`data/voice/` 안의 wav·txt는 **git에 올리지 마세요** (실제 목소리).

### 3. 동화 글

- 카탈로그: `content/stories/*.txt` (YAML 머리말에 `title`, `id`, `order`)
- 새 이야기를 추가한 뒤 오디오를 다시 생성하면 됩니다.

### 4. 오디오 생성 (MLX)

한 편 (검증된 CLI — wav 출력):

```bash
source .venv/bin/activate
scripts/clone_story.sh data/voice/reference.wav data/voice/reference.txt \
  content/stories/ui-joeun-hyeongje.txt out/story.wav
```

카탈로그 단축 (기본 출력 `data/audio/<id>.m4a`):

```bash
scripts/clone_story.sh content/stories/ui-joeun-hyeongje.txt
```

전체 (모델은 한 번만 로드):

```bash
python scripts/generate_all.py
```

쉼·청크 (검증 기본: `--max-chars 120`, `--pause 0.35`):

```bash
python scripts/clone_story.py content/stories/ui-joeun-hyeongje.txt \
  --sentence-pause 0.35 --paragraph-pause 0.75 --max-chars 120
```

생성 파일: `data/audio/<id>.m4a` (역시 git 제외).

#### 대사(따옴표) 스타일 — EQ (기본 **끔**)

동화 원문에서 `"…"` / `‘…’` 안의 **대사**는 별도 TTS 청크로 읽지만, **기본값은 내레이션과 동일한 음색**입니다 (대사 전용 EQ·페이드 후처리 없음).

| 환경 변수 | 설명 |
|-----------|------|
| `STORY_VOICE_DIALOGUE_STYLE=1` | 대사 후처리 **켬** (`clone_story.py`는 플래그 없을 때 이 env를 따름) |
| `STORY_VOICE_DIALOGUE_EQ_PRESET` | 스타일 켠 뒤 프리셋: `airy` (기본), `bright`, `warm` — `off`면 EQ 없음 |
| `STORY_VOICE_DIALOGUE_EQ` | ffmpeg `-af` 체인 직접 지정 (프리셋보다 우선). `0` / `off` / `none` 이면 EQ 없음 |
| `STORY_VOICE_DIALOGUE_STYLE=0` | 대사 후처리 끔 (`clone_story.py --no-dialogue-style` 동일) |
| `STORY_VOICE_DIALOGUE_PITCH_ST` / `STORY_VOICE_DIALOGUE_GAIN_DB` | 기본 0 (선택) |

다시 airy EQ를 쓰려면 예: `STORY_VOICE_DIALOGUE_STYLE=1` (또는 launchd/`.env`에 동일 설정).

각 TTS 청크는 후처리(EQ 등) **이후** 무음을 붙입니다 (내레이션·대사 공통). **모든 줄**에 기본 **25ms** (`STORY_VOICE_CHUNK_TAIL_PAD_SEC`, 기본 `0.025`)를 더하고, TTS 꼬리가 거의 없이 딱 끊긴 경우에만 **추가 65ms** (`STORY_VOICE_CHUNK_TAIL_GUARD_EXTRA_SEC`, 기본 `0.065`, `STORY_VOICE_CHUNK_TAIL_GUARD=1` 기본)를 더해 tight 끝 **합계 약 90ms** — 여유 있게 끝나는 줄은 baseline **25ms만** 추가됩니다 (tight일 때만 pad하는 방식이 아님).

**문장 끝 처리 (TTS 입력)** — Qwen3-TTS 음성 복제가 마지막 음절을 아직 큰 소리일 때 10ms 안에 끊는 경우가 있어(특히 Harry 참조 음성), 합성 단계에서 막습니다. 후처리는 무음만 덧붙이므로 이미 끊긴 소리는 되살리지 못합니다.

| 환경 변수 | 설명 |
|-----------|------|
| `STORY_VOICE_TTS_TRAILING_ELLIPSIS` | 청크 TTS **입력**에만 끝에 ` …` 추가 (기본 `1`). 화면 이야기 글·매니페스트·ASR 발음 검증은 원래 문장 그대로. 이미 `…`/`...`로 끝나면 그대로 |
| `STORY_VOICE_TAIL_ABRUPT_RETRIES` | 원본 청크 끝이 뚝 끊기면 다시 생성하는 최대 횟수 (기본 `2`, `0`이면 끔). 가장 자연스럽게 잦아드는 테이크를 사용 |
| `STORY_VOICE_TAIL_ABRUPT_MAX_DECAY_MS` | 10ms 프레임 기준 -20dB→-50dB(피크 대비) 감쇠가 이 값 이하이면 끊김 (기본 `10`). `..._HI_DB`(-20) / `..._LO_DB`(-50) / `..._EOF_DB`(-35, 파일이 이보다 큰 소리로 끝나면 끊김)로 조정 |

대사 청크 처리 순서: 페이드 인 → (선택) 피치/게인 → EQ → **입력 평균 음량에 맞춤** → 피크 리미터 (`alimiter`, 약 -1 dBFS). (페이드 아웃은 제거 — concat 직전 무음 패드로 경계 처리)

**이야기 전체 마무리**

| 환경 변수 | 설명 |
|-----------|------|
| `STORY_VOICE_LOUDNORM` | 완성본 concat **후** ffmpeg `loudnorm` 2-pass (기본 `1`) |
| `STORY_VOICE_LOUDNORM_I` | 통합 LUFS 목표 (기본 `-16`) — 대사 EQ 상대 밸런스는 유지 |
| `STORY_VOICE_ASR_VERIFY` | 청크 ASR 검증·재시도 (기본 `0`, opt-in). CER 0.18, 최대 2회, 50%↑ 실패 시 일괄 재시도 생략. **웹에서 내 목소리로 만들기** 확인 모달의 **발음 확인 후 자동 재생성** 체크 시 JSON `asrVerify`가 있으면 그 값이 우선하고, 없으면 이 환경 변수를 따름 (CLI·`generate_all.py`는 환경 변수만 사용) |
| `STORY_VOICE_IDLE_UNLOAD_SECONDS` | `serve.py` 생성 워커가 **대기열이 비고** 작업도 없을 때 이 시간(초) 동안 유휴하면 TTS 모델을 언로드 (`gc` + MLX 캐시 정리). 기본 `600`. `0` 이하이면 끔 |
| `STORY_VOICE_MLX_CACHE_LIMIT_MB` | MLX free-cache 상한 (MB). TTS 모델 로드 직전 적용. 기본 `1024`. `0` 이하이면 설정 안 함 |

참조 음성은 이야기당 한 번 로드합니다. ASR 검증 시 TTS/ASR 모델은 16GB급 메모리를 위해 번갈아 로드합니다.

### 5. 웹 플레이어 + 다시 만들기

```bash
source .venv/bin/activate
python scripts/serve.py
# 기본: http://127.0.0.1:8765/ — Cloudflare Tunnel은 localhost:8765 로 프록시
# 집 Wi‑Fi에서 포트 직접 열기: python scripts/serve.py --host 0.0.0.0
```

- **이야기** 탭 (로그인 필요): 카탈로그 재생·다운로드. **기본 낭독**은 가입 직후 공용 음성으로 들을 수 있고, **내 목소리**는 목소리 탭에서 참조를 저장한 뒤 이야기마다 **내 목소리로 만들기** / **다시 만들기** (선택 생성). 서버 자원을 독점하지 않도록 전체 일괄 생성(`/api/generation/all`)은 제거되어 410을 돌려줍니다. 요청은 내부 대기열에서 한 편씩 차례로 처리됩니다.
- **목소리** 탭 (로그인 회원): 녹음/업로드 → 받아쓰기 확인 → 저장 (회원 모두 가능).
- 비로그인: 이야기 글·목록만 (`/api/catalog`는 `hasAudio: false`). 오디오 URL은 **401**.
- 헤더: **로그인** / **회원가입**. 세션은 HttpOnly 쿠키 `sv_session`.
- 생성은 **단일 MLX 워커**(작업 1개씩, 대기열 최대 2). 회원별·기본 낭독 작업이 같은 큐를 공유합니다.
- IP당 요청 제한·업로드 상한 (`CF-Connecting-IP` 지원).

#### 저장소 (로컬)

| 경로 | 용도 |
|------|------|
| `data/voice/default/default-narration-source.wav` | **기본 낭독** 참조 원본 — **git에 포함** (배포 시 `git pull`로 동봉) |
| `data/voice/default/reference.wav` / `reference.txt` | 서버가 첫 생성 시 만드는 로컬 파일 (git 제외) — [`data/voice/default/README.md`](data/voice/default/README.md) |
| `data/audio/default/<id>.m4a` | 카탈로그 전체용 **공용** 기본 낭독 (회원 가입 시 없으면 서버가 생성 요청) |
| `data/users/<userId>/voice/` | 회원 **개인** 참조 음성 + `history/` 백업 |
| `data/users/<userId>/audio/<id>.m4a` | 회원 **개인** 낭독 (있으면 재생 시 기본보다 우선) |
| `data/voice/`, `data/audio/` | **레거시** 공용 경로 — 삭제하지 않음. 운영자(`STORY_VOICE_ADMIN_EMAILS`) 첫 사용 시 `data/users/<id>/voice/`로 **복사**만 함 |

재생 우선순위: **개인 m4a → 기본 m4a**. 다른 회원의 개인 파일은 제공하지 않습니다.

#### 기본 낭독 목소리

- `data/voice/default/default-narration-source.wav`는 **저장소에 커밋**되어 있습니다. 별도 복사 없이 `git pull`로 Mac mini에 받습니다.
- `reference.txt`는 없으면 `content/record_script.txt`와 동일한 받아쓰기로 자동 생성됩니다.
- 서버 기동·신규 가입 시 빠진 `data/audio/default/*.m4a`를 **한 번씩** 생성합니다.

#### 계정·권한

| 구분 | 설명 |
|------|------|
| **회원** | 로그인 후 기본 낭독 재생, 개인 목소리 저장, (저장 후) 선택 이야기 **내 목소리** 생성·재생성 |
| **운영자** | `STORY_VOICE_ADMIN_EMAILS`에 있는 이메일 — 서버만 인식(브라우저에 표시 안 함), 레거시 `data/voice` 참조 자동 이전. 카탈로그·인프라 운영용 (첫 가입자 자동 운영자 아님) |

SQLite: `data/story_voice.db` (git 제외). 비밀번호는 scrypt.

**API (JSON, 쿠키 세션 + CSRF)**

| 메서드 | 경로 | 설명 |
|--------|------|------|
| GET | `/api/config` | `csrfToken`, `hasPersonalVoice`, `user`, `assetVersions` |
| GET | `/api/catalog` | 로그인 시 회원별 `hasAudio` / `audioSource` (`personal` \| `default`); 비로그인은 글만 |
| GET | `/api/users/nickname-available?nickname=` | 닉네임 중복 (`^[a-zA-Z0-9_가-힣]{2,12}$`) |
| POST | `/api/users/signup/send-verification` | 이메일 인증코드 (Resend, 60초 재전송 쿨다운) |
| POST | `/api/users/signup` | 가입 (`loginId`, `nickname`, `password`, `verificationCode`) |
| POST | `/api/auth/login` | 로그인 → 세션 쿠키 |
| POST | `/api/auth/logout` | 로그아웃 |
| GET | `/api/auth/me` | 현재 사용자 (`user` 또는 `null`) |

목소리·개인 생성 API는 **로그인** + `X-CSRF-Token`. 개인 생성은 `hasPersonalVoice` 필요 (`need_personal_voice`). 오디오 GET도 로그인 필요.

**환경 변수 (메일·세션)**

```bash
# 필수 (프로덕션): STORY_VOICE_PRODUCTION=1 이면 반드시 설정
export STORY_VOICE_SESSION_SECRET="$(openssl rand -base64 48)"

# Resend (baem.app 도메인 인증됨). 키 없으면 서버 로그에 코드만 출력
export RESEND_API_KEY="re_..."
export STORY_VOICE_MAIL_FROM='Story Voice <noreply@baem.app>'   # 기본값 동일
export STORY_VOICE_MAIL_MODE=resend   # resend | log

# 운영자 이메일 (쉼표 구분, 대소문자 무시). 비어 있으면 운영자 없음(서버 시작 시 경고)
export STORY_VOICE_ADMIN_EMAILS="you@example.com"
```

개발만: `STORY_VOICE_SESSION_SECRET` 없으면 `data/.session_secret`에 자동 생성 (gitignore).

Linux/CI에서 HTTP·대기열·ffmpeg·인증 검증:

```bash
python scripts/test_auth_flow.py
python scripts/test_generation_flow.py   # STORY_VOICE_GENERATOR=fake
python scripts/test_voice_upload_flow.py
python scripts/test_per_user_audio.py
python scripts/test_user_public.py
python scripts/test_static_assets.py
python scripts/test_user_reference_version.py
```

### 6. Mac mini 배포 (launchd + Tunnel)

저장소 경로 `~/story-voice`, 에이전트 예: `app.baem.story-voice` (ProgramArguments는 `.venv`의 Python으로 `scripts/serve.py`).

```bash
cd ~/story-voice
git pull   # 기본 낭독 원본 default-narration-source.wav 포함
source .venv/bin/activate
uv pip install -r requirements-mlx.txt
# launchd 재시작 (사용 중인 방법에 맞게)
launchctl kickstart -k gui/$(id -u)/app.baem.story-voice
```

`git pull` 후 `data/voice/default/default-narration-source.wav`가 있어야 합니다. 없으면 브랜치/릴리스가 오래됐거나 sparse checkout을 확인하세요. 개인 목소리·생성 m4a·`data/users/`는 여전히 로컬만입니다.

Tunnel은 `http://127.0.0.1:8765` 를 `https://story-voice.baem.app` 등으로 노출합니다. `serve.py`는 기본 `127.0.0.1`에만 바인드합니다.

`serve.py`는 `web/catalog.json`(공개 메타)을 갱신하고, 재생은 `/api/catalog` + 로그인 세션으로 회원별 오디오를 제공합니다 (Safari용 HTTP Range).

## 프로젝트 구조

| 경로 | 설명 |
|------|------|
| `content/stories/` | 동화 원문 + 제목 메타데이터 |
| `content/recording_guide.md` | 목소리 녹음 가이드 |
| `data/voice/default/` | 기본 낭독 참조 (로컬만) |
| `data/audio/default/` | 기본 낭독 `.m4a` (로컬만) |
| `data/users/<id>/voice|audio/` | 회원별 참조·낭독 (로컬만) |
| `data/voice/`, `data/audio/` | 레거시 공용 (로컬만, 백업 유지) |
| `scripts/clone_story.py` | 한 편 TTS (~120자 청크, mlx-audio `generate`, ffmpeg concat) |
| `scripts/generate_all.py` | 모든 편 일괄 생성 |
| `scripts/story_catalog.py` | `web/catalog.json` 빌드 |
| `scripts/serve.py` | 웹 UI, 목소리 API, 생성 대기열, 오디오 서빙 |
| `scripts/voice_service.py` | 참조 음성 저장·백업·ffmpeg 변환 |
| `scripts/generation_service.py` | 단일 워커 생성 큐 |
| `content/record_script.txt` | 웹에 표시되는 녹음 대본 |
| `web/` | 다크 테마 UI (한국어) |

## 검증 (완료)

Mac mini M2 (16GB), `Qwen3-TTS-12Hz-1.7B-Base-8bit`, mlx-audio 0.6.0, Python 3.12 — 약 23초 샘플+받아쓰기로 「의좋은 형제」 전편(약 1분 41초) 낭독 품질 검증을 통과했습니다.

## 로컬 모델

Qwen3-TTS 12Hz Base를 쓴다. Apple Silicon용 MLX로 로컬에서 돌린다.

| 메모리 | 모델 | 이유 |
|---|---|---|
| 16GB 이상 | `Qwen3-TTS-12Hz-1.7B-Base` 8-bit | 샘플과 받아쓰기를 함께 쓰는 클로닝. 동화 읽기 품질은 이쪽이 낫다. |
| 8GB | `Qwen3-TTS-12Hz-0.6B-Base` | 메모리에 들어간다. 복제 유사도는 1.7B보다 낮다. |

같은 샘플로 들어보고 한국어 낭독이 밋밋하면, 비교 대상은 MLX로 돌아가는 CosyVoice 3 0.5B다. CUDA 전용 모델은 이 머신에서 빼는 편이 낫다.

## 통과한 다음

계정(가족 로그인)은 웹에 들어갔다. 결제·학습 콘텐츠는 그 뒤에 둔다.
