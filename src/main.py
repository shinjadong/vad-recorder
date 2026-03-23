"""VAD Recorder 메인 루프 — 상시 대기, 음성 감지 시 녹음."""

import logging
import signal
import sys
import time
from pathlib import Path

import numpy as np
import yaml

# sounddevice import는 오디오 백엔드 가용성에 따라 분기
try:
    import sounddevice as sd
    HAS_SOUNDDEVICE = True
except (ImportError, OSError):
    HAS_SOUNDDEVICE = False

from .vad import SileroVAD
from .recorder import VADRecorder
from .sync import FileSync


def load_config(path: str = "config.yaml") -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def setup_logging(config: dict):
    log_cfg = config.get("logging", {})
    level = getattr(logging, log_cfg.get("level", "INFO").upper())
    log_file = log_cfg.get("file")

    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file:
        log_dir = Path(log_file).parent
        log_dir.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file))

    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
    )


def run_sounddevice(config: dict, vad: SileroVAD, recorder: VADRecorder, syncer: FileSync):
    """sounddevice 기반 실시간 오디오 캡처."""
    sr = config["vad"]["sampling_rate"]
    window = config["vad"]["window_size_samples"]

    buf = np.zeros(0, dtype=np.float32)

    def audio_callback(indata, frames, time_info, status):
        nonlocal buf
        if status:
            logging.warning(f"오디오 상태: {status}")
        # indata: (frames, channels) → mono float32
        buf = np.append(buf, indata[:, 0])

    stream = sd.InputStream(
        samplerate=sr,
        channels=1,
        dtype="float32",
        blocksize=window,
        callback=audio_callback,
    )

    logging.info(f"🎤 sounddevice 스트림 시작 (sr={sr}, window={window})")
    syncer.start()

    with stream:
        while True:
            # 버퍼에서 window 단위로 처리
            while len(buf) >= window:
                chunk = buf[:window]
                buf = buf[window:]
                saved = recorder.feed(chunk)
                if saved:
                    syncer.add(saved)
            time.sleep(0.01)  # CPU 절약


def run_termux_mic(config: dict, vad: SileroVAD, recorder: VADRecorder, syncer: FileSync):
    """termux-microphone-record 기반 캡처 (fallback).

    termux-microphone-record는 파일로 녹음하므로,
    짧은 청크를 반복 녹음하여 스트리밍을 시뮬레이션한다.
    """
    import subprocess
    import tempfile
    import wave

    sr = config["vad"]["sampling_rate"]
    window = config["vad"]["window_size_samples"]
    chunk_sec = 2  # 2초 단위로 녹음

    logging.info(f"🎤 termux-microphone-record fallback 모드 (sr={sr})")
    syncer.start()

    while True:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp:
            # termux-microphone-record: 짧게 녹음
            cmd = [
                "termux-microphone-record",
                "-f", tmp.name,
                "-l", str(chunk_sec),
                "-r", str(sr),
                "-c", "1",
                "-e", "pcm",
            ]
            try:
                subprocess.run(cmd, check=True, capture_output=True, timeout=chunk_sec + 5)
                time.sleep(chunk_sec + 0.5)  # 녹음 완료 대기
                subprocess.run(["termux-microphone-record", "-q"], capture_output=True)
            except (subprocess.CalledProcessError, FileNotFoundError) as e:
                logging.error(f"termux-microphone-record 실패: {e}")
                time.sleep(1)
                continue

            # WAV 읽기
            try:
                with wave.open(tmp.name, "rb") as wf:
                    frames = wf.readframes(wf.getnframes())
                    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
            except Exception:
                continue

        # window 단위로 VAD 처리
        for i in range(0, len(audio) - window + 1, window):
            chunk = audio[i : i + window]
            saved = recorder.feed(chunk)
            if saved:
                syncer.add(saved)


def main():
    config = load_config(
        str(Path(__file__).resolve().parent.parent / "config.yaml")
    )
    setup_logging(config)

    logging.info("=" * 50)
    logging.info("VAD Recorder 시작")
    logging.info("=" * 50)

    # VAD 모델 로드
    model_path = Path(__file__).resolve().parent.parent / config["vad"]["model_path"]
    vad = SileroVAD(
        model_path=str(model_path),
        threshold=config["vad"]["threshold"],
        sampling_rate=config["vad"]["sampling_rate"],
    )
    logging.info(f"✅ Silero VAD 로드 (threshold={vad.threshold})")

    # 레코더 & 싱커
    recorder = VADRecorder(vad, config)
    syncer = FileSync(config)

    # 종료 핸들러
    def shutdown(sig, frame):
        logging.info("🛑 종료 신호 수신...")
        syncer.stop()
        logging.info("👋 VAD Recorder 종료")
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    # 오디오 백엔드 선택
    if HAS_SOUNDDEVICE:
        try:
            # sounddevice가 실제로 작동하는지 테스트
            sd.query_devices()
            run_sounddevice(config, vad, recorder, syncer)
        except (sd.PortAudioError, OSError) as e:
            logging.warning(f"sounddevice 사용 불가: {e}")
            logging.info("termux-microphone-record로 전환")
            run_termux_mic(config, vad, recorder, syncer)
    else:
        run_termux_mic(config, vad, recorder, syncer)


if __name__ == "__main__":
    main()
