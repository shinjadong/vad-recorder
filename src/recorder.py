"""마이크 입력 + VAD 기반 녹음 — WAV 16kHz mono."""

import logging
import struct
import time
import wave
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np

from .vad import SileroVAD

logger = logging.getLogger(__name__)


class VADRecorder:
    """VAD 기반 녹음기.

    상시 마이크 스트림을 받아 음성 구간만 WAV로 저장한다.

    상태 머신:
        IDLE → (speech detected) → RECORDING
        RECORDING → (silence > threshold) → IDLE + 파일 저장
    """

    def __init__(self, vad: SileroVAD, config: dict):
        self.vad = vad
        self.sr = config["vad"]["sampling_rate"]
        self.window = config["vad"]["window_size_samples"]

        # 타이밍 (samples 단위로 변환)
        self.min_speech_samples = int(
            config["vad"]["min_speech_duration_ms"] * self.sr / 1000
        )
        self.min_silence_samples = int(
            config["vad"]["min_silence_duration_ms"] * self.sr / 1000
        )
        self.pad_samples = int(
            config["vad"]["speech_pad_duration_ms"] * self.sr / 1000
        )

        # 녹음 설정
        rec = config["recorder"]
        self.output_dir = Path(rec["output_dir"])
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.max_bytes = rec.get("max_file_size_mb", 50) * 1024 * 1024

        # 상태
        self._recording = False
        self._speech_buf: list[np.ndarray] = []
        self._speech_samples = 0
        self._silence_samples = 0

        # 패딩용 링버퍼 (speech 시작 전 오디오 보존)
        pad_chunks = max(1, self.pad_samples // self.window)
        self._pre_buf: deque[np.ndarray] = deque(maxlen=pad_chunks)

        self._files_saved = 0

    @property
    def is_recording(self) -> bool:
        return self._recording

    def feed(self, chunk: np.ndarray) -> str | None:
        """512-sample 청크를 먹여서 상태 머신 구동.

        Returns:
            저장된 파일 경로 (녹음 종료 시) 또는 None
        """
        is_speech = self.vad.is_speech(chunk)

        if not self._recording:
            self._pre_buf.append(chunk.copy())
            if is_speech:
                self._speech_samples += len(chunk)
                if self._speech_samples >= self.min_speech_samples:
                    # 녹음 시작
                    self._recording = True
                    self._silence_samples = 0
                    # 패딩 버퍼를 speech_buf 앞에 넣기
                    self._speech_buf = list(self._pre_buf)
                    self._pre_buf.clear()
                    logger.info("🎙️ 음성 감지 → 녹음 시작")
            else:
                self._speech_samples = 0
            return None

        # RECORDING 상태
        self._speech_buf.append(chunk.copy())

        if is_speech:
            self._silence_samples = 0
        else:
            self._silence_samples += len(chunk)

        # 파일 크기 제한 체크
        current_bytes = sum(len(c) for c in self._speech_buf) * 2  # int16 = 2bytes
        if current_bytes >= self.max_bytes:
            logger.warning("⚠️ 파일 크기 제한 도달 → 강제 저장")
            return self._save_and_reset()

        # 무음 지속 → 녹음 종료
        if self._silence_samples >= self.min_silence_samples:
            return self._save_and_reset()

        return None

    def _save_and_reset(self) -> str | None:
        """현재 버퍼를 WAV로 저장하고 상태 초기화."""
        if not self._speech_buf:
            self._reset()
            return None

        audio = np.concatenate(self._speech_buf)

        # 후방 패딩의 무음 부분 트리밍 (pad_samples만큼 남김)
        trim_point = max(0, len(audio) - self._silence_samples + self.pad_samples)
        audio = audio[:trim_point]

        if len(audio) < self.min_speech_samples:
            logger.debug("음성 너무 짧음 → 버림")
            self._reset()
            return None

        # 파일명: YYYYMMDD_HHMMSS_NNN.wav
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._files_saved += 1
        filename = f"{ts}_{self._files_saved:03d}.wav"
        filepath = self.output_dir / filename

        self._write_wav(filepath, audio)
        duration = len(audio) / self.sr
        logger.info(f"💾 저장: {filepath.name} ({duration:.1f}초)")

        self._reset()
        return str(filepath)

    def _write_wav(self, path: Path, audio: np.ndarray):
        """float32 오디오 → 16bit WAV 저장."""
        # float32 [-1.0, 1.0] → int16
        audio_int16 = np.clip(audio * 32767, -32768, 32767).astype(np.int16)
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)  # 16bit
            wf.setframerate(self.sr)
            wf.writeframes(audio_int16.tobytes())

    def _reset(self):
        """녹음 상태 초기화."""
        self._recording = False
        self._speech_buf.clear()
        self._speech_samples = 0
        self._silence_samples = 0
        self._pre_buf.clear()
