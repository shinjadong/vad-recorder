"""Silero VAD ONNX 래퍼 — CPU 전용, 경량 음성 감지."""

from pathlib import Path

import numpy as np
import onnxruntime as ort


class SileroVAD:
    """Silero VAD v5 ONNX wrapper.

    16kHz 오디오 스트림에서 512-sample 윈도우 단위로
    음성 확률(0.0~1.0)을 반환한다.
    """

    def __init__(
        self,
        model_path: str = "models/silero_vad.onnx",
        threshold: float = 0.5,
        sampling_rate: int = 16000,
    ):
        self.threshold = threshold
        self.sampling_rate = sampling_rate
        self.window_size = 512 if sampling_rate == 16000 else 256

        path = Path(model_path)
        if not path.exists():
            raise FileNotFoundError(f"VAD 모델 없음: {path}")

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.log_severity_level = 3  # suppress warnings
        self.session = ort.InferenceSession(str(path), sess_options=opts)

        # LSTM 내부 상태 초기화
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._sr = np.array(sampling_rate, dtype=np.int64)

    def reset_state(self):
        """LSTM 상태 초기화 (새 세션 시작 시)."""
        self._state = np.zeros((2, 1, 128), dtype=np.float32)

    def __call__(self, audio_chunk: np.ndarray) -> float:
        """512-sample 오디오 청크 → 음성 확률 반환.

        Args:
            audio_chunk: float32 배열, shape (512,) 또는 (1, 512)

        Returns:
            음성 확률 (0.0 ~ 1.0)
        """
        if audio_chunk.ndim == 1:
            audio_chunk = audio_chunk[np.newaxis, :]  # (1, 512)

        ort_inputs = {
            "input": audio_chunk.astype(np.float32),
            "state": self._state,
            "sr": self._sr,
        }
        out, self._state = self.session.run(None, ort_inputs)
        return float(out.squeeze())

    def is_speech(self, audio_chunk: np.ndarray) -> bool:
        """threshold 기준으로 음성 여부 판정."""
        return self(audio_chunk) >= self.threshold
