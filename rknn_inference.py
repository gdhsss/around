import os
import threading
import time

import numpy as np

try:
    from rknnlite.api import RKNNLite
    #pip install rknn-toolkit-lite2==2.3.0
except ImportError:
    RKNNLite = None


class RKNNEmotionClassifier:
    """Use recent RR intervals to run emotion classification with RKNN."""

    def __init__(self, model_path='model_cnnlstm_full_int8.rknn', emotion_labels=None):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        self.model_path = model_path if os.path.isabs(model_path) else os.path.join(base_dir, model_path)
        self.emotion_labels = list(emotion_labels) if emotion_labels is not None else None
        self.rknn = None
        self._initialized = False
        self._lock = threading.Lock()

    @staticmethod
    def build_input_from_rr(rr_intervals, required_rr_count=60):
        rr_array = np.asarray(rr_intervals, dtype=np.float32).reshape(-1)
        if rr_array.size < required_rr_count:
            raise ValueError(
                f'RR intervals are insufficient for inference: {rr_array.size}/{required_rr_count}'
            )

        rr_array = rr_array[-required_rr_count:]
        if not np.all(np.isfinite(rr_array)):
            raise ValueError('RR intervals contain non-finite values')
        if np.any(rr_array <= 0):
            raise ValueError('RR intervals must be positive')

        sdnn = float(np.std(rr_array, ddof=1)) if rr_array.size > 1 else 0.0
        rr_diff = np.diff(rr_array)
        rmssd = float(np.sqrt(np.mean(np.square(rr_diff)))) if rr_diff.size > 0 else 0.0

        feature_vector = np.concatenate(
            [rr_array, np.array([sdnn, rmssd], dtype=np.float32)]
        ).astype(np.float32, copy=False)
        return feature_vector.reshape(1, required_rr_count + 2), sdnn, rmssd

    def _ensure_initialized(self):
        if self._initialized:
            return

        if RKNNLite is None:
            raise RuntimeError('rknnlite is not installed; cannot run RKNN inference')
        if not os.path.exists(self.model_path):
            raise FileNotFoundError(f'RKNN model not found: {self.model_path}')

        self.rknn = RKNNLite()
        ret = self.rknn.load_rknn(self.model_path)
        if ret != 0:
            raise RuntimeError(f'load_rknn failed with code {ret}')

        ret = self.rknn.init_runtime()
        if ret != 0:
            raise RuntimeError(f'init_runtime failed with code {ret}')

        self._initialized = True

    def infer_from_rr_intervals(self, rr_intervals, required_rr_count=60):
        model_input, sdnn, rmssd = self.build_input_from_rr(
            rr_intervals, required_rr_count=required_rr_count
        )

        with self._lock:
            self._ensure_initialized()
            t0 = time.perf_counter()
            outputs = self.rknn.inference(inputs=[model_input])
            infer_ms = (time.perf_counter() - t0) * 1000.0

        logits = np.asarray(outputs[0], dtype=np.float32)
        if logits.ndim == 1:
            pred_idx = int(np.argmax(logits))
            score_vector = logits.tolist()
        else:
            pred_idx = int(np.argmax(logits, axis=1)[0])
            score_vector = logits[0].tolist()

        label = None
        if self.emotion_labels and 0 <= pred_idx < len(self.emotion_labels):
            label = self.emotion_labels[pred_idx]

        return {
            'pred_idx': pred_idx,
            'label': label,
            'logits': score_vector,
            'infer_ms': infer_ms,
            'sdnn': sdnn,
            'rmssd': rmssd,
            'rr_count': required_rr_count,
            'model_input': model_input,
        }

    def release(self):
        with self._lock:
            if self.rknn is not None:
                self.rknn.release()
                self.rknn = None
            self._initialized = False

    def __del__(self):
        try:
            self.release()
        except Exception:
            pass
