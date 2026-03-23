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

## 설계 결정: Python vs 저레벨 언어

### 고려사항
- **Python + ONNX Runtime**: Termux에서 바로 실행, 프로토타이핑 빠름, Silero 공식 지원
- **Rust/C**: 배터리/CPU 효율 최적, 하지만 Termux 크로스컴파일 복잡
- **결론**: Python(ONNX)으로 MVP → 배터리/성능 이슈 발생 시 핵심 루프만 Rust로 교체

### Termux 환경 제약
- Android NDK 기반 빌드 환경
- PyAudio/PortAudio 대신 `termux-microphone-record` 또는 `sounddevice` 사용 가능
- ONNX Runtime은 Termux에서 pip 설치 가능 (ARM64)

## Termux 세팅 가이드

```bash
# 1. 기본 패키지
pkg update && pkg upgrade -y
pkg install python python-pip git openssh termux-api

# 2. Termux:API 앱 설치 (F-Droid/GitHub)
# → 마이크 접근, 배터리 최적화 해제 등

# 3. Python 의존성
pip install numpy onnxruntime sounddevice

# 4. Silero VAD 모델 다운로드
# (구현 시 자동 다운로드 또는 번들)

# 5. 마이크 권한
termux-microphone-record --help  # 권한 팝업 승인

# 6. 배터리 최적화 해제 (필수)
# Android 설정 → 앱 → Termux → 배터리 → 제한 없음

# 7. Wake Lock (화면 꺼져도 실행 유지)
termux-wake-lock
```

## 디렉토리 구조 (예정)

```
vad-recorder/
├── README.md
├── config.yaml          # VAD 파라미터 + 전송 설정
├── src/
│   ├── vad.py           # Silero VAD 래퍼
│   ├── recorder.py      # 마이크 입력 + WAV 저장
│   ├── sync.py          # 파일 전송 (rsync/scp)
│   └── main.py          # 메인 루프
├── models/              # Silero ONNX 모델
└── recordings/          # 녹음 파일 (gitignore)
```

## 실행

```bash
# 기본 실행
python src/main.py

# 백그라운드 (Termux)
nohup python src/main.py &
# 또는
termux-wake-lock && python src/main.py
```

## TODO

- [ ] Silero VAD ONNX 래퍼 구현
- [ ] Termux 마이크 입력 스트림 구현
- [ ] VAD 기반 녹음 시작/중지 로직
- [ ] config.yaml 기반 파라미터 로딩
- [ ] 파일 자동 전송 (Tailscale + rsync)
- [ ] systemd (termux-services) 등록으로 부팅 시 자동 시작
- [ ] 배터리 사용량 프로파일링
- [ ] Python 성능 부족 시 핵심 루프 Rust 포팅 검토

## 관련 프로젝트

- [Silero VAD](https://github.com/snakers4/silero-vad) — 경량 음성 감지 모델
- [consciousness-bridge](project) — 의식 통합 파이프라인
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper) — CTranslate2 기반 Whisper 추론
