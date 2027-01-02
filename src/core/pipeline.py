"""Decoupled realtime pipeline: Audio -> VAD -> ASR -> Translation -> Callback."""

from __future__ import annotations

from collections.abc import Callable
from queue import Empty, Queue
import threading
import time
import numpy as np

from src.asr.engine import SenseVoiceEngine
from src.asr.vad import SpeechSegmenter
from src.audio.capture import LoopbackCapture
from src.core.events import AppProfile, SegmentEvent, SubtitleEvent
from src.translate.base import Translator
from src.translate.context import TranslationContext


class SubtitlePipeline:
    """Thread-decoupled pipeline mirroring the future Rust channel architecture."""

    def __init__(
        self,
        config: dict,
        profile: AppProfile,
        translator: Translator,
        on_subtitle: Callable[[SubtitleEvent], None],
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self.config = config
        self.profile = profile
        self.translator = translator
        self.on_subtitle = on_subtitle
        self.on_status = on_status

        audio_cfg = config["audio"]
        vad_cfg = config["vad"]
        asr_cfg = config["asr"]
        tr_cfg = config["translation"]

        self._sample_rate = int(audio_cfg.get("sample_rate", 16000))
        # 缩短音频队列至 ~2.4s，避免积压带来高延迟
        self._audio_queue: Queue[np.ndarray] = Queue(maxsize=80)
        # 正式断句专用队列（不与草稿混装，防止草稿挤掉 final）
        self._asr_queue: Queue[np.ndarray | None] = Queue(maxsize=32)
        self._translate_queue: Queue[tuple[SegmentEvent, AppProfile, int] | None] = Queue(maxsize=32)
        self._draft_asr_lock = threading.Lock()
        self._pending_draft_asr: np.ndarray | None = None
        self._draft_translate_lock = threading.Lock()
        self._pending_draft_translate: tuple[SegmentEvent, AppProfile, int] | None = None
        self._draft_translate_event = threading.Event()
        self._draft_seq = 0
        self._last_draft_tr_text = ""
        self._dropped_final_count = 0

        self._context = TranslationContext(max_pairs=int(tr_cfg.get("context_window", 3)))
        self._translate_drafts = bool(tr_cfg.get("translate_drafts", True))
        self._vad = SpeechSegmenter(
            model_path=vad_cfg["model_path"],
            sample_rate=self._sample_rate,
            threshold=float(vad_cfg.get("threshold", 0.45)),
            min_silence_ms=int(vad_cfg.get("min_silence_ms", 550)),
            min_speech_ms=int(vad_cfg.get("min_speech_ms", 250)),
            max_speech_sec=float(vad_cfg.get("max_speech_sec", 6.5)),
            on_status=on_status,
        )
        self._asr = SenseVoiceEngine(
            model_dir=asr_cfg["model_dir"],
            sample_rate=self._sample_rate,
            num_threads=int(asr_cfg.get("num_threads", 4)),
            provider=str(asr_cfg.get("provider", "cpu")),
            use_itn=bool(asr_cfg.get("use_itn", True)),
            reuse_auto=bool(asr_cfg.get("reuse_auto", True)),
            on_status=on_status,
        )
        self._capture = LoopbackCapture(
            on_frame=self._enqueue_audio,
            sample_rate=self._sample_rate,
            frame_ms=int(audio_cfg.get("frame_ms", 30)),
            device_index=audio_cfg.get("device_index"),
            on_status=on_status,
        )

        self._running = False
        self._state_lock = threading.Lock()
        self._history_lock = threading.Lock()
        self._utt_id = 0
        self._profile_lock = threading.Lock()
        self._profile_epoch = 0
        self._latest_displayed_utt_id = 0
        self._threads: list[threading.Thread] = []
        self.history: list[SubtitleEvent] = []
        self._max_history = 5000

    def clear_history(self) -> None:
        lock = getattr(self, "_history_lock", None)
        if lock is not None:
            with lock:
                self.history.clear()
        else:
            self.history.clear()

    def _append_history(self, event: SubtitleEvent) -> None:
        lock = getattr(self, "_history_lock", None)
        if lock is None:
            self.history.append(event)
            return
        with lock:
            self.history.append(event)
            if len(self.history) > getattr(self, "_max_history", 5000):
                self.history = self.history[-self._max_history :]

    def _put_final_safe(self, q: Queue, item, label: str) -> None:
        """Enqueue a final segment with brief backpressure; never silently drop."""
        try:
            q.put(item, timeout=0.5)
        except Exception:
            self._dropped_final_count += 1
            self._emit_status(f"{label}队列拥塞，累计丢弃正式断句: {self._dropped_final_count}")

    def _put_drop_oldest(self, q: Queue, item, label: str) -> None:
        if q.full():
            try:
                q.get_nowait()
                self._emit_status(f"{label}队列已满，已丢弃最旧一条以保持实时性")
            except Empty:
                pass
        try:
            q.put_nowait(item)
        except Exception:
            pass

    def _emit_status(self, msg: str) -> None:
        if self.on_status:
            self.on_status(msg)

    def _enqueue_audio(self, frame: np.ndarray) -> None:
        if not self._running:
            return
        if frame.size > 0:
            rms = float(np.sqrt(np.mean(frame * frame)))
            level = min(1.0, rms * 10.0)
            self.audio_level = level
            if rms >= 0.003:
                self.last_sound_mono = time.monotonic()
        if self._audio_queue.full():
            try:
                self._audio_queue.get_nowait()
            except Empty:
                pass
        self._audio_queue.put_nowait(frame)

    def set_profile(self, profile: AppProfile) -> None:
        with self._profile_lock:
            self.profile = profile
            self._profile_epoch += 1
            self._context.clear()
        self._emit_status(f"已切换预设: {profile.name} ({profile.src_lang} → {profile.dst_lang})")

    def _snapshot_profile(self) -> tuple[AppProfile, int]:
        with self._profile_lock:
            return self.profile, self._profile_epoch

    def start(self) -> None:
        if self._running:
            return
        self.audio_level = 0.0
        self.last_sound_mono = time.monotonic()
        self._running = True
        self._threads = [
            threading.Thread(target=self._vad_worker, name="VadWorker", daemon=True),
            threading.Thread(target=self._asr_worker, name="AsrWorker", daemon=True),
            threading.Thread(target=self._translate_worker, name="TranslateWorker", daemon=True),
        ]
        for t in self._threads:
            t.start()
        self._capture.start()
        self._emit_status("字幕流水线已启动")

    def stop(self) -> None:
        state_lock = getattr(self, "_state_lock", None)
        if state_lock is not None:
            with state_lock:
                if not self._running:
                    return
                self._running = False
                threads = list(self._threads)
                self._threads.clear()
        else:
            if not self._running:
                return
            self._running = False
            threads = list(self._threads)
            self._threads.clear()
        self._capture.stop()
        self.audio_level = 0.0
        # 按流水线顺序依次排空并发送哨兵，确保 VAD flush 的尾句不会被提前退出丢掉
        for t in threads:
            t.join(timeout=3.0)
        self._emit_status("字幕流水线已停止")

    def _vad_worker(self) -> None:
        last_partial_ts = 0.0
        partial_interval_sec = 0.65
        while self._running or not self._audio_queue.empty():
            try:
                frame = self._audio_queue.get(timeout=0.08)
            except Empty:
                continue
            emitted_final = False
            for seg in self._vad.push(frame):
                emitted_final = True
                last_partial_ts = time.monotonic()
                with self._draft_asr_lock:
                    self._pending_draft_asr = None
                self._put_final_safe(self._asr_queue, seg, "ASR")
            if self._running and not emitted_final and self._asr_queue.empty():
                now = time.monotonic()
                if now - last_partial_ts >= partial_interval_sec:
                    partial = self._vad.get_partial(min_ms=600)
                    if partial is not None:
                        last_partial_ts = now
                        with self._draft_asr_lock:
                            self._pending_draft_asr = partial

        for seg in self._vad.flush():
            self._put_final_safe(self._asr_queue, seg, "ASR")
        with self._draft_asr_lock:
            self._pending_draft_asr = None
        self._asr_queue.put(None)

    def _asr_worker(self) -> None:
        last_draft_text = ""
        eof = False
        while not eof:
            is_final = True
            samples = None
            try:
                raw = self._asr_queue.get_nowait()
                if raw is None:
                    eof = True
                    continue
                samples = raw
            except Empty:
                with self._draft_asr_lock:
                    if self._pending_draft_asr is not None:
                        samples = self._pending_draft_asr
                        self._pending_draft_asr = None
                        is_final = False
            if samples is None:
                try:
                    raw = self._asr_queue.get(timeout=0.08)
                except Empty:
                    continue
                if raw is None:
                    eof = True
                    continue
                samples = raw
                is_final = True

            profile, epoch = self._snapshot_profile()
            t0 = time.perf_counter()
            try:
                text = self._asr.transcribe(samples, language=profile.src_lang)
            except Exception as exc:
                if is_final:
                    self._emit_status(f"ASR 错误: {exc}")
                continue
            if not text:
                continue

            if not is_final:
                if text == last_draft_text:
                    continue
                last_draft_text = text
                draft_seg = SegmentEvent(
                    utt_id=self._utt_id + 1,
                    is_final=False,
                    src_lang=profile.src_lang,
                    text=text,
                    timestamp_ms=int(time.time() * 1000),
                )
                self.on_subtitle(
                    SubtitleEvent.from_segment(
                        draft_seg,
                        dst_lang=profile.dst_lang,
                        status="draft",
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                    )
                )
                # 排队做一次可覆盖的草稿翻译（由 translation.translate_drafts 控制）
                if self._translate_drafts and len(text.strip()) >= 2 and text != self._last_draft_tr_text:
                    with self._draft_translate_lock:
                        self._draft_seq += 1
                        self._pending_draft_translate = (draft_seg, profile, epoch, self._draft_seq)
                        self._draft_translate_event.set()
                continue

            last_draft_text = ""
            self._last_draft_tr_text = ""
            with self._draft_translate_lock:
                self._draft_seq += 1
                self._pending_draft_translate = None
                self._draft_translate_event.clear()
            self._utt_id += 1
            duration_ms = max(400, int(round(samples.size * 1000 / self._sample_rate))) if samples.size else 2000
            seg = SegmentEvent(
                utt_id=self._utt_id,
                is_final=True,
                src_lang=profile.src_lang,
                text=text,
                timestamp_ms=int(time.time() * 1000),
                duration_ms=duration_ms,
            )
            self._latest_displayed_utt_id = seg.utt_id
            # Emit source immediately so user sees low-latency text before translation finishes
            self.on_subtitle(
                SubtitleEvent.from_segment(
                    seg,
                    dst_lang=profile.dst_lang,
                    status="translating",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                )
            )
            self._put_final_safe(self._translate_queue, (seg, profile, epoch), "翻译")

        with self._draft_translate_lock:
            self._pending_draft_translate = None
            self._draft_translate_event.clear()
        self._translate_queue.put(None)

    def _translate_worker(self) -> None:
        eof = False
        while not eof:
            # 优先处理正式断句；空闲时再处理最新一条草稿翻译（自动跳过过期草稿）
            item = None
            try:
                raw = self._translate_queue.get_nowait()
                if raw is None:
                    eof = True
                    continue
                item = raw
            except Empty:
                with self._draft_translate_lock:
                    if self._pending_draft_translate is not None:
                        item = self._pending_draft_translate
                        self._pending_draft_translate = None
                        self._draft_translate_event.clear()
            if item is None:
                try:
                    raw = self._translate_queue.get(timeout=0.08)
                except Empty:
                    continue
                if raw is None:
                    eof = True
                    continue
                item = raw

            draft_seq = -1
            if len(item) == 4:
                seg, profile, epoch, draft_seq = item
            else:
                seg, profile, epoch = item
            is_draft = not seg.is_final
            if is_draft:
                if (
                    epoch != self._profile_epoch
                    or seg.utt_id <= self._latest_displayed_utt_id
                    or draft_seq != self._draft_seq
                ):
                    continue
                self._last_draft_tr_text = seg.text
                t0 = time.perf_counter()

                def _on_draft_delta(
                    partial: str,
                    _seg: SegmentEvent = seg,
                    _prof: AppProfile = profile,
                    _epoch: int = epoch,
                    _seq: int = draft_seq,
                ) -> None:
                    if (
                        _epoch != self._profile_epoch
                        or _seg.utt_id <= self._latest_displayed_utt_id
                        or _seq != self._draft_seq
                    ):
                        return
                    if not self._translate_queue.empty():
                        return
                    self.on_subtitle(
                        SubtitleEvent.from_segment(
                            _seg,
                            dst_lang=_prof.dst_lang,
                            translated=partial,
                            status="draft",
                            latency_ms=int((time.perf_counter() - t0) * 1000),
                        )
                    )

                try:
                    translated = self.translator.translate(
                        seg.text,
                        profile=profile,
                        context_pairs=None,
                        on_delta=_on_draft_delta,
                    )
                    if (
                        epoch == self._profile_epoch
                        and seg.utt_id > self._latest_displayed_utt_id
                        and draft_seq == self._draft_seq
                        and self._translate_queue.empty()
                    ):
                        self.on_subtitle(
                            SubtitleEvent.from_segment(
                                seg,
                                dst_lang=profile.dst_lang,
                                translated=translated,
                                status="draft",
                                latency_ms=int((time.perf_counter() - t0) * 1000),
                            )
                        )
                except Exception:
                    # 草稿翻译失败静默跳过，等正式断句统一重试
                    pass
                continue

            t0 = time.perf_counter()

            def _on_delta(partial: str, _seg: SegmentEvent = seg, _prof: AppProfile = profile, _epoch: int = epoch) -> None:
                if _epoch != self._profile_epoch or _seg.utt_id < self._latest_displayed_utt_id:
                    return
                self.on_subtitle(
                    SubtitleEvent.from_segment(
                        _seg,
                        dst_lang=_prof.dst_lang,
                        translated=partial,
                        status="translating",
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                    )
                )

            try:
                translated = self.translator.translate(
                    seg.text,
                    profile=profile,
                    context_pairs=self._context.snapshot() if epoch == self._profile_epoch else None,
                    on_delta=_on_delta,
                )
                with self._profile_lock:
                    same_epoch = epoch == self._profile_epoch
                    if same_epoch:
                        self._context.add(seg.text, translated)
                event = SubtitleEvent.from_segment(
                    seg,
                    dst_lang=profile.dst_lang,
                    translated=translated,
                    status="final",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                )
                self._append_history(event)
                if same_epoch:
                    self.on_subtitle(event)
            except Exception as exc:
                self._emit_status(f"翻译失败: {exc}")
                err_ev = SubtitleEvent.from_segment(
                    seg,
                    dst_lang=profile.dst_lang,
                    status="error",
                    error=str(exc),
                )
                # 翻译失败也保留原文记录，导出 SRT 时不丢句
                self._append_history(err_ev)
                if epoch == self._profile_epoch:
                    self.on_subtitle(err_ev)

        # drain finished

    def export_srt(self, out_path: str) -> int:
        """Export subtitle history to an .srt file sorted and guaranteed non-overlapping."""
        lock = getattr(self, "_history_lock", None)
        if lock is not None:
            with lock:
                snap = list(self.history)
        else:
            snap = list(self.history)
        if not snap:
            return 0
        ordered = sorted(snap, key=lambda item: (item.timestamp_ms, item.utt_id))
        base_ms = ordered[0].timestamp_ms
        lines: list[str] = []
        total = len(ordered)
        for idx, item in enumerate(ordered, 1):
            start_ms = max(0, item.timestamp_ms - base_ms)
            dur = item.duration_ms if item.duration_ms > 0 else 2500
            end_ms = start_ms + min(max(dur, 900), 6500)
            if idx < total:
                next_start = max(0, ordered[idx].timestamp_ms - base_ms)
                if next_start > start_ms:
                    end_ms = max(start_ms + 1, min(end_ms, next_start - 1))
                else:
                    end_ms = start_ms + 1
            body = f"{item.text}\n{item.translated}" if item.translated else item.text
            lines.append(
                f"{idx}\n"
                f"{_fmt_srt_time(start_ms)} --> {_fmt_srt_time(end_ms)}\n"
                f"{body}\n"
            )
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        return total


def _fmt_srt_time(ms: int) -> str:
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, millis = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{millis:03d}"
