"""pack-parser: read and inspect Matrix `.pack` recordings."""

import os as _os

# NumPy's bundled OpenBLAS reserves a buffer per CPU thread when it is
# imported: about 490 MB on a 16-thread PC.  The app does no heavy linear
# algebra, so two threads are as fast and save ~450 MB.  This must run
# before numpy is imported; an explicit setting by the user still wins.
for _name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS"):
    _os.environ.setdefault(_name, "2")


from .pack import Channel, Frame, Pack, jpeg_size, open_pack
from .proto import Field
from .container import Record

__all__ = ["Pack", "Frame", "Channel", "open_pack", "jpeg_size", "Field", "Record"]
__version__ = "0.11.0"
