"""파일 동기화 — Tailscale + rsync/scp로 녹음 파일 전송."""

import logging
import subprocess
import time
from pathlib import Path
from threading import Thread

logger = logging.getLogger(__name__)


class FileSync:
    """녹음 파일을 원격 서버로 주기적 전송."""

    def __init__(self, config: dict):
        sync = config["sync"]
        self.enabled = sync.get("enabled", True)
        self.method = sync.get("method", "rsync")
        self.target_host = sync["target_host"]
        self.target_path = sync["target_path"]
        self.interval = sync.get("interval_seconds", 300)
        self.delete_after = sync.get("delete_after_sync", True)
        self.source_dir = Path(config["recorder"]["output_dir"])

        self._running = False
        self._thread: Thread | None = None
        self._pending: list[str] = []

    def add(self, filepath: str):
        """전송 대기열에 파일 추가."""
        if self.enabled:
            self._pending.append(filepath)

    def start(self):
        """백그라운드 동기화 스레드 시작."""
        if not self.enabled:
            logger.info("📡 동기화 비활성화됨")
            return
        self._running = True
        self._thread = Thread(target=self._sync_loop, daemon=True)
        self._thread.start()
        logger.info(
            f"📡 동기화 시작: {self.method} → {self.target_host} "
            f"(매 {self.interval}초)"
        )

    def stop(self):
        """동기화 중지. 남은 파일 마지막 전송 시도."""
        self._running = False
        if self._pending:
            self._transfer_pending()

    def _sync_loop(self):
        """주기적 전송 루프."""
        while self._running:
            time.sleep(self.interval)
            if self._pending:
                self._transfer_pending()

    def _transfer_pending(self):
        """대기열의 파일들을 전송."""
        files = self._pending.copy()
        self._pending.clear()

        # 존재하는 파일만 필터
        existing = [f for f in files if Path(f).exists()]
        if not existing:
            return

        logger.info(f"📤 {len(existing)}개 파일 전송 중...")

        try:
            if self.method == "rsync":
                self._rsync(existing)
            elif self.method == "scp":
                self._scp(existing)
            elif self.method == "taildrop":
                self._taildrop(existing)
            else:
                logger.error(f"알 수 없는 전송 방법: {self.method}")
                return

            if self.delete_after:
                for f in existing:
                    Path(f).unlink(missing_ok=True)
                logger.info(f"🗑️ 로컬 파일 {len(existing)}개 삭제")

        except subprocess.CalledProcessError as e:
            logger.error(f"❌ 전송 실패: {e}")
            # 실패한 파일은 대기열에 복귀
            self._pending.extend(existing)

    def _rsync(self, files: list[str]):
        dest = f"{self.target_host}:{self.target_path}"
        cmd = ["rsync", "-avz", "--progress"] + files + [dest]
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        logger.info(f"✅ rsync 완료 → {dest}")

    def _scp(self, files: list[str]):
        dest = f"{self.target_host}:{self.target_path}"
        cmd = ["scp"] + files + [dest]
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        logger.info(f"✅ scp 완료 → {dest}")

    def _taildrop(self, files: list[str]):
        for f in files:
            cmd = ["tailscale", "file", "cp", f, f"{self.target_host}:"]
            subprocess.run(cmd, check=True, capture_output=True, timeout=60)
        logger.info(f"✅ taildrop 완료 → {self.target_host}")
