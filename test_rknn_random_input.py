import os
import numpy as np
from rknnlite.api import RKNNLite

rr = np.random.uniform(650, 1100, 60).astype(np.float32)
x = np.concatenate([rr, [rr.std(ddof=1), np.sqrt(np.mean(np.diff(rr) ** 2))]]).reshape(1, 62)
np.save("random_input.npy", x)
model = os.path.join(os.path.dirname(__file__), "model_cnnlstm_full_int8.rknn")
rknn = RKNNLite()
assert rknn.load_rknn(model) == 0, "load_rknn failed"
assert rknn.init_runtime() == 0, "init_runtime failed"
y = rknn.inference(inputs=[x])[0]
print("input shape:", x.shape)
print("pred:", int(np.argmax(y)))
print("output:", y)
rknn.release()
