import numpy as np
from rknnlite.api import RKNNLite

rknn = RKNNLite()
ret = rknn.load_rknn('model_cnnlstm_full_int8.rknn')
assert ret == 0, ret

ret = rknn.init_runtime()
assert ret == 0, ret

# 输入必须和训练/导出一致: [1,62] float32
x62 = np.load('sample_0000.npy').astype(np.float32)  # shape=(1,62)
outputs = rknn.inference(inputs=[x62])

logits = outputs[0]
pred = int(np.argmax(logits, axis=1)[0])
print('pred =', pred, 'logits =', logits)

rknn.release()