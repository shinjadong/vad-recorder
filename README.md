# VAD Recorder — Silero VAD 기반 24시간 음성 녹음 자동화

루팅된 Android 태블릿(Termux)에서 백그라운드로 상시 대기하며, **음성이 감지될 때만 녹음**하는 경량 파이프라인.

## 목적

Consciousness Bridge 파이프라인의 입력 레이어:
```
[태블릿 마이크]
  → Silero VAD (상시 대기, ~1MB 모델, CPU 전용)
  → 음성 감지 시 녹음 (WAV/OGG)
  → Tailscale/rsync로 프레데터 노트북 전송
  → Whisper Large V3 Turbo-ko 전사
  → consciousness-bridge → Supabase daily_log
```

## 현재 상태 (2026-03-23)

### 완료
- [x] Silero VAD v5 ONNX 래퍼 (`src/vad.py`) — 모델 로드 + 추론 검증 완료
- [x] 상태머신 기반 레코더 (`src/recorder.py`) — IDLE↔RECORDING, WAV 저장 검증
- [x] 파일 동기화 (`src/sync.py`) — rsync/scp/taildrop 지원
- [x] 메인 루프 (`src/main.py`) — sounddevice / termux-mic 자동 전환
- [x] Silero VAD ONNX 모델 다운로드 (models/silero_vad.onnx, 2.3MB)
- [x] config.yaml 파라미터 로딩

### 미해결: 오디오 캡처
- [x] proot(Ubuntu) 환경에서 Python + ONNX Runtime 설치 완료
- [ ] **마이크 캡처 미연결** — 아래 "오디오 캡처 이슈" 참조

## 오디오 캡처 이슈 (proot 환경)

### 문제
proot-distro(Ubuntu 22.04) 내에서 Android 하드웨어 마이크에 직접 접근 불가:
- **ALSA 직접 접근**: `hw:0,14` 등 캡처 디바이스가 보이지만, Android AudioFlinger가 exclusive lock → `set_params` 실패
- **PulseAudio**: `module-alsa-source` 로드 실패 (같은 이유)
- **sounddevice**: PortAudio → ALSA → 같은 제약
- `/dev/snd/pcmC0D14c` raw read → "File descriptor in bad state"

### 탐색한 ALSA 디바이스 (MediaTek mt6989-mt6681)
| 디바이스 | 채널 | 용도 추정 |
|---------|------|----------|
| hw:0,13 (Capture_1) | 16 in | 마이크 어레이 |
| hw:0,14 (Capture_2) | 2 in | 내장 마이크 (주 후보) |
| hw:0,15~20 (Capture_3~8) | 2 in each | 보조 마이크 |

지원 포맷: S16_LE / S24_LE / S32_LE, 8000~192000Hz, 1~2ch

### 해결 방향: ADB + Windows에서 세팅

Windows PC에서 ADB를 통해 태블릿의 Termux **네이티브 레이어**(proot 아님)에서 오디오 캡처를 설정해야 함.

#### 방법 1: Termux 네이티브에서 전체 실행
```bash
# Windows → ADB shell → Termux
adb shell run-as com.termux bash

# Termux 네이티브에서 Python + 의존성 설치
pkg install python termux-api
pip install numpy onnxruntime sounddevice pyyaml

# termux-microphone-record로 Android AudioRecord API 사용
termux-microphone-record --help
```

#### 방법 2: 2-Layer (캡처: Termux native, VAD: proot)
```bash
# Layer 1: Termux native — 오디오 캡처 → /sdcard/ 에 WAV 청크 저장
# Layer 2: proot — /sdcard/ 에서 읽어서 VAD 처리

# 공유 경로 (양쪽 접근 가능 확인됨):
# /sdcard/vad-recorder/audio-pipe/
```

#### 방법 3: Termux native + PulseAudio 브릿지
```bash
# Termux 네이티브에서 PulseAudio 실행 (Android 오디오 접근 가능)
pkg install pulseaudio
pulseaudio --start

# proot에서 Termux PulseAudio에 연결
export PULSE_SERVER=unix:/data/data/com.termux/files/usr/tmp/pulse-server
```

**권장: 방법 1** — Termux 네이티브에서 전부 실행이 가장 간단.

## 아키텍처

```
┌─────────────────────────────────────────────┐
│  ws-tab-s10 (Samsung Tab, rooted, Termux)   │
│                                             │
│  ┌───────────┐    ┌──────────────────────┐  │
│  │ Microphone│───▶│ Silero VAD (ONNX)    │  │
│  └───────────┘    │ - 512 samples/chunk  │  │
│                   │ - CPU only, <1MB     │  │
│                   └──────┬───────────────┘  │
│                          │ speech detected   │
│                   ┌──────▼───────────────┐  │
│                   │ Recorder             │  │
│                   │ - WAV 16kHz mono     │  │
│                   │ - 무음 N초 → 파일 저장  │  │
│                   └──────┬───────────────┘  │
│                          │                  │
│                   ┌──────▼───────────────┐  │
│                   │ File Sync            │  │
│                   │ - Tailscale + rsync  │  │
│                   │ - 또는 scp/taildrop  │  │
│                   └──────────────────────┘  │
└─────────────────────────────────────────────┘
           │
           ▼  Tailscale (100.97.52.122 → 100.110.183.47)
┌─────────────────────────────────────────────┐
│  Predator Laptop (i9-14900HX, RTX 4070 8GB) │
│                                             │
│  Whisper Large V3 Turbo-ko (faster-whisper) │
│  → consciousness-bridge                     │
│  → Supabase daily_log                       │
└─────────────────────────────────────────────┘
```

## Silero VAD 파라미터

| 파라미터 | 기본값 | 설명 |
|---------|--------|------|
| `threshold` | 0.5 | 음성 판정 민감도 (0.0~1.0). 낮을수록 민감 |
| `min_speech_duration_ms` | 250 | 최소 음성 길이 (ms). 이하는 무시 |
| `min_silence_duration_ms` | 2000 | 무음 지속 시 녹음 중지 (ms) |
| `speech_pad_duration_ms` | 400 | 음성 앞뒤 여유 패딩 (ms) |
| `sampling_rate` | 16000 | 샘플링 레이트 (8000 또는 16000) |
| `window_size_samples` | 512 | VAD 처리 단위 (16kHz 기준 512) |

## 상태 머신 (recorder.py)

```
         speech >= min_speech_duration
  IDLE ─────────────────────────────────▶ RECORDING
   ▲                                        │
   │    silence >= min_silence_duration      │
   └────────────────────────────────────────┘
                  (save WAV)
```

- **히스테리시스 설계**: 짧은 잡음에 트리거되지 않고, 말 사이 쉼에 끊기지 않음
- **패딩**: speech_pad_duration_ms로 앞뒤 음성 보존 (첫/마지막 음절 잘림 방지)
- **링버퍼**: IDLE 상태에서 pre-buffer 유지 → 녹음 시작 시 앞부분 포함

## 디렉토리 구조

```
vad-recorder/
├── README.md
├── config.yaml          # VAD 파라미터 + 전송 설정
├── requirements.txt     # Python 의존성
├── src/
│   ├── __init__.py
│   ├── vad.py           # Silero VAD v5 ONNX 래퍼
│   ├── recorder.py      # 상태머신 기반 마이크 녹음
│   ├── sync.py          # 파일 전송 (rsync/scp/taildrop)
│   └── main.py          # 메인 루프 (오디오 백엔드 자동 선택)
├── models/
│   └── silero_vad.onnx  # Silero VAD v5 (2.3MB, .gitignore)
└── recordings/          # 녹음 파일 (.gitignore)
```

## 실행

```bash
# 의존성 설치
pip install -r requirements.txt

# Silero VAD 모델 다운로드 (없으면)
curl -L -o models/silero_vad.onnx \
  https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx

# 실행
python -m src.main

# 백그라운드 (Termux)
termux-wake-lock && nohup python -m src.main &
```

## ADB 세팅 가이드 (Windows → 태블릿)

```bash
# 1. ADB 연결
adb devices

# 2. Termux 셸 진입
adb shell run-as com.termux bash -l

# 3. 패키지 설치
pkg install python termux-api git rsync
pip install numpy onnxruntime sounddevice pyyaml

# 4. 프로젝트 클론
cd ~ && git clone https://github.com/shinjadong/vad-recorder.git
cd vad-recorder

# 5. 모델 다운로드
curl -L -o models/silero_vad.onnx \
  https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx

# 6. 마이크 권한 (최초 1회)
termux-microphone-record --help

# 7. 배터리 최적화 해제
# Android 설정 → 앱 → Termux → 배터리 → 제한 없음

# 8. 실행
termux-wake-lock
python -m src.main
```

## 관련 프로젝트

- [Silero VAD](https://github.com/snakers4/silero-vad) — 경량 음성 감지 모델
- [consciousness-bridge](project) — 의식 통합 파이프라인
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper) — CTranslate2 기반 Whisper 추론
