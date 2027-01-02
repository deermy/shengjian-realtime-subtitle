"""Unit tests for ShengJian (subtitle_app) core logic and pipeline guarantees."""

from __future__ import annotations

import json
from pathlib import Path
from queue import Queue
import sys
import tempfile
import threading
import time
import unittest
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.asr.engine import _is_noise_or_hallucination
from src.audio.capture import _LinearResampler, LoopbackCapture
from src.core.events import AppProfile, SubtitleEvent, load_profiles, write_json_atomic
from src.core.pipeline import SubtitlePipeline
from src.translate.context import TranslationContext
from src.translate.llm_client import OpenAICompatTranslator, normalize_chat_base_url


class TestCoreHelpers(unittest.TestCase):
    def test_hallucination_and_noise_filter(self) -> None:
        self.assertTrue(_is_noise_or_hallucination(""))
        self.assertTrue(_is_noise_or_hallucination("。。。！？"))
        self.assertTrue(_is_noise_or_hallucination("谢谢观看。"))
        self.assertTrue(_is_noise_or_hallucination("Thank you for watching."))
        self.assertFalse(_is_noise_or_hallucination("Thank you for watching our English podcast about travel today."))
        self.assertFalse(_is_noise_or_hallucination("おはようございます"))
        self.assertFalse(_is_noise_or_hallucination("Hello world"))

    def test_normalize_chat_base_url(self) -> None:
        self.assertEqual(
            normalize_chat_base_url("https://opencode.ai/inference/go"),
            "https://opencode.ai/inference/go/openai/v1",
        )
        self.assertEqual(
            normalize_chat_base_url("https://api.openai.com/v1/chat/completions"),
            "https://api.openai.com/v1",
        )
        self.assertEqual(
            normalize_chat_base_url("http://127.0.0.1:18080/v1/models"),
            "http://127.0.0.1:18080/v1",
        )

    def test_resampler_and_ring_buffer(self) -> None:
        rs = _LinearResampler()
        a = np.linspace(-1, 1, 1440, dtype=np.float32)
        out1 = rs.resample(a, 48000, 16000)
        out2 = rs.resample(a, 48000, 16000)
        self.assertEqual(out1.shape, (480,))
        self.assertTrue(np.allclose(out1, out2))

        # Anti-aliasing check: 14 kHz tone at 48 kHz should be strongly attenuated at 16 kHz
        t = np.arange(1440, dtype=np.float32) / 48000.0
        hf = np.sin(2 * np.pi * 14000.0 * t).astype(np.float32)
        hf_out = rs.resample(hf, 48000, 16000)
        self.assertLess(float(np.sqrt(np.mean(hf_out * hf_out))), 0.05)

        cap = LoopbackCapture(on_frame=lambda _: None)
        cap._ring_append(out1)
        cap._ring_append(out2)
        self.assertEqual(cap._ring_end - cap._ring_start, 960)

    def test_translator_client_refcount_thread_safety(self) -> None:
        tr = OpenAICompatTranslator("https://example.com/v1", "k", "m")
        c1, _, _ = tr._acquire_client()
        tr.update_config("https://example.com/v1", "k2", "m2")
        self.assertFalse(c1.is_closed)
        tr._release_client(c1)
        self.assertTrue(c1.is_closed)
        tr.close()

    def test_atomic_write_and_malformed_profile_skip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cfg.json"
            write_json_atomic(p, {"ok": True})
            self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {"ok": True})

            prof_dir = Path(td) / "profiles"
            prof_dir.mkdir()
            (prof_dir / "bad.json").write_text("{broken json", encoding="utf-8")
            (prof_dir / "missing_keys.json").write_text("{}", encoding="utf-8")
            (prof_dir / "good.json").write_text(
                json.dumps({"id": "good", "name": "Good", "src_lang": "en", "dst_lang": "zh"}),
                encoding="utf-8",
            )
            loaded = load_profiles(prof_dir)
            self.assertEqual(list(loaded.keys()), ["good"])

    def test_export_srt_sorted_non_overlapping_and_keeps_error_src(self) -> None:
        p = SubtitlePipeline.__new__(SubtitlePipeline)
        p.history = [
            SubtitleEvent(utt_id=2, is_final=True, src_lang="ja", text="second", timestamp_ms=2000, translated="", status="error", duration_ms=1500),
            SubtitleEvent(utt_id=1, is_final=True, src_lang="ja", text="first", timestamp_ms=1000, translated="一", status="final", duration_ms=5000),
            SubtitleEvent(utt_id=3, is_final=True, src_lang="ja", text="third", timestamp_ms=2050, translated="三", status="final", duration_ms=1500),
        ]
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out.srt"
            self.assertEqual(p.export_srt(str(out)), 3)
            txt = out.read_text(encoding="utf-8")
            self.assertIn("00:00:00,000 --> 00:00:00,999", txt)
            self.assertIn("00:00:01,000 --> 00:00:01,049", txt)
            self.assertIn("00:00:01,050 --> 00:00:02,550", txt)
            self.assertIn("second", txt)

    def test_vad_hard_cap_splits_continuous_speech(self) -> None:
        from src.asr.vad import SpeechSegmenter

        class FakeSeg:
            def __init__(self, samples):
                self.samples = samples

        class FakeSilero:
            def __init__(self):
                self._buf = []
                self._queue = []
                self.reset_called = False

            def accept_waveform(self, frame):
                self._buf.append(frame)

            def is_speech_detected(self):
                return len(self._buf) > 0

            @property
            def current_segment(self):
                return FakeSeg(np.concatenate(self._buf))

            def flush(self):
                if self._buf:
                    self._queue.append(FakeSeg(np.concatenate(self._buf)))
                    self._buf.clear()

            def empty(self):
                return len(self._queue) == 0

            @property
            def front(self):
                return self._queue[0]

            def pop(self):
                self._queue.pop(0)

            def reset(self):
                self.reset_called = True
                self._buf.clear()

        vad = SpeechSegmenter(Path("__nonexistent__.onnx"), sample_rate=16000, max_speech_sec=2.8)
        fake = FakeSilero()
        vad._vad = fake
        emitted = []
        # 4 seconds of continuous loud audio with no silence
        for _ in range(8):
            emitted.extend(vad.push(np.full(8000, 0.2, dtype=np.float32)))
        self.assertEqual(len(emitted), 1)
        self.assertLessEqual(emitted[0].size, int(16000 * 4.0))
        self.assertTrue(fake.reset_called)
        # Tail after valley cut must be re-fed to VAD instead of dropped
        self.assertGreater(len(fake._buf), 0)

    def test_asr_normalize_audio_guardrails(self) -> None:
        from src.asr.engine import _normalize_audio

        quiet_noise = np.full(1600, 0.001, dtype=np.float32)
        self.assertTrue(np.allclose(_normalize_audio(quiet_noise), quiet_noise))

        soft_speech = np.full(1600, 0.02, dtype=np.float32)
        boosted = _normalize_audio(soft_speech)
        self.assertGreater(float(np.mean(boosted)), float(np.mean(soft_speech)) * 3.0)
        self.assertLessEqual(float(np.max(np.abs(boosted))), 0.98)


class TestPipelineDrain(unittest.TestCase):
    def test_stop_drains_vad_flush_tail_sentence(self) -> None:
        class FakeVAD:
            def push(self, frame):
                return []

            def get_partial(self, min_ms=600):
                return None

            def flush(self):
                return [np.ones(1600, dtype=np.float32)]

        class FakeASR:
            def transcribe(self, samples, language="auto"):
                time.sleep(0.05)
                return "tail"

        class FakeTranslator:
            def translate(self, text, profile, context_pairs=None, on_delta=None):
                time.sleep(0.05)
                return f"译:{text}"

        class FakeCapture:
            def start(self):
                pass

            def stop(self):
                pass

        p = SubtitlePipeline.__new__(SubtitlePipeline)
        p._sample_rate = 16000
        p._audio_queue = Queue(maxsize=80)
        p._asr_queue = Queue(maxsize=32)
        p._translate_queue = Queue(maxsize=32)
        p._draft_asr_lock = threading.Lock()
        p._pending_draft_asr = None
        p._draft_translate_lock = threading.Lock()
        p._pending_draft_translate = None
        p._draft_translate_event = threading.Event()
        p._draft_seq = 0
        p._last_draft_tr_text = ""
        p._dropped_final_count = 0
        p._translate_drafts = True
        p._running = True
        p._utt_id = 0
        p._profile_lock = threading.Lock()
        p._profile_epoch = 0
        p._latest_displayed_utt_id = 0
        p.history = []
        p.on_status = None
        p.on_subtitle = lambda _ev: None
        p._vad = FakeVAD()
        p._asr = FakeASR()
        p._capture = FakeCapture()
        p.translator = FakeTranslator()
        p._context = TranslationContext(max_pairs=2)
        p.profile = AppProfile(id="t", name="t", src_lang="en", dst_lang="zh")
        p._threads = [
            threading.Thread(target=p._vad_worker, daemon=True),
            threading.Thread(target=p._asr_worker, daemon=True),
            threading.Thread(target=p._translate_worker, daemon=True),
        ]
        for t in p._threads:
            t.start()
        p.stop()
        self.assertEqual(len(p.history), 1)
        self.assertEqual(p.history[0].translated, "译:tail")


if __name__ == "__main__":
    unittest.main()
