"""pack-parser: read and inspect Matrix `.pack` recordings."""

from .pack import Channel, Frame, Pack, jpeg_size, open_pack
from .proto import Field
from .container import Record

__all__ = ["Pack", "Frame", "Channel", "open_pack", "jpeg_size", "Field", "Record"]
__version__ = "0.10.1"
