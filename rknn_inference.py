import numpy as np
import time
from rknnlite.api import RKNNLite

rknn = RKNNLite()
ret = rknn.load_rknn('model_cnnlstm_full_int8.rknn')
assert ret == 0, ret

ret = rknn.init_runtime()
assert ret == 0, ret

# 输入必须和训练/导出一致: [1,62] float32
# x62 = np.load('sample_0000.npy').astype(np.float32)  # shape=(1,62)
x62 = np.random.rand(1, 62).astype(np.float32)
t0 = time.perf_counter()
outputs = rknn.inference(inputs=[x62])
infer_ms = (time.perf_counter() - t0) * 1000.0

logits = outputs[0]
pred = int(np.argmax(logits, axis=1)[0])
print('pred =', pred, 'logits =', logits)
print(f'infer time = {infer_ms:.3f} ms')

rknn.release()
