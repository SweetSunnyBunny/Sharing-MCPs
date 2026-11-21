"""Process-wide lock serializing heavyweight ML model construction.

HuggingFace loaders (transformers / accelerate low_cpu_mem_usage path) briefly
patch torch.nn.Module parameter registration process-wide during
from_pretrained. If another thread builds a torch model inside that window,
its parameters land on the meta device and the later .to(device) fails with
"Cannot copy out of meta tensor; no data!". A local TTS warmup and an
embedding model load that start on separate threads at startup can collide
this way, so every heavyweight model constructor should hold this lock.
"""

import threading

MODEL_LOAD_LOCK = threading.Lock()
