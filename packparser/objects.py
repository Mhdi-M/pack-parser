"""Pack-native bounding boxes.

The Matrix client publishes its perception results as ``ObstacleProto.Obstacles``
messages inside the recording.  Every obstacle carries both halves of a box:

* ``img_info.rect`` - the 2D pixel rectangle on the camera image (left, top,
  right, bottom).  This is what the client draws over the video.
* ``img_info.box`` - the eight corners of the 3D box in image space.
* ``world_info`` - position, size, heading and velocity in ego coordinates.

``PackBox`` mirrors :class:`packparser.mf4.ObjectBox` so the BEV, 3D view and
object table keep working unchanged, and adds the pixel data the camera overlay
needs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

#: ``ObstacleProto.ObstacleType`` values seen in the recordings.
OBSTACLE_TYPE_NAMES = {
    0: "VehicleRear",
    1: "VehicleFull",
    2: "Pedestrian",
    3: "TrafficSign",
    4: "TrafficLight",
    5: "ParkingSlot",
    6: "RoadSign",
    7: "CrosswalkLine",
    8: "TrafficArrow",
    9: "TrafficCone",
    10: "Barrel",
    11: "YieldMark",
    12: "SpeedMark",
    13: "Character",
    14: "StopLine",
    15: "Diamond",
    16: "BicycleSign",
    17: "SpeedBumps",
    18: "Cyclist",
    19: "ParkingLock",
    20: "SpeedCamera",
    21: "TrafficLightLens",
    22: "LeakedCar",
    23: "ConstructZone",
    50: "Unknown",
    51: "Animal",
    52: "WarningTriangle",
    53: "Fence",
    54: "PedHead",
    55: "Bicycle",
}

#: Collapse the enum onto the colour buckets used by the MF4 views.
CLASS_BUCKET = {
    0: 1,  1: 1, 22: 1,
    2: 5, 54: 5, 18: 5, 55: 5,
    5: 4,
}

#: Corner order of ``PerceptionBaseProto.Box3D`` (as stored in the message).
BOX3D_CORNERS = (
    "lower_lt", "lower_lb", "lower_rb", "lower_rt",
    "upper_lt", "upper_lb", "upper_rb", "upper_rt",
)

#: Edges of the box, indexing into ``BOX3D_CORNERS``.
BOX3D_EDGES = (
    (0, 1), (1, 2), (2, 3), (3, 0),
    (4, 5), (5, 6), (6, 7), (7, 4),
    (0, 4), (1, 5), (2, 6), (3, 7),
)


#: Offset applied to the raw track id so a rear/full pair and the pedestrian
#: channel keep distinct UI identities while the label still shows the track id.
UID_OFFSET = {
    ("vehicle_result", 1): 0,
    ("vehicle_result", 0): 100_000,
    ("ped_result", 2): 200_000,
}


def type_name(type_id: int | None) -> str:
    if type_id is None:
        return "unknown"
    return OBSTACLE_TYPE_NAMES.get(int(type_id), f"type {type_id}")


@dataclass
class PackBox:
    """One obstacle from a pack channel, in pixels and in ego coordinates."""

    index: int
    object_id: int
    type_id: int
    channel: str = ""
    uid: int = 0
    conf: float = 0.0
    rect: tuple[float, float, float, float] | None = None
    corners: list[tuple[float, float]] = field(default_factory=list)
    poly: list[tuple[float, float]] = field(default_factory=list)
    #: The same geometry as fractions of the perception image (0..1).  The pack
    #: stores a downscaled camera preview, so the overlay maps these onto it.
    norm_rect: tuple[float, float, float, float] | None = None
    norm_corners: list[tuple[float, float]] = field(default_factory=list)
    dist_x: float = 0.0
    dist_y: float = 0.0
    length: float = 0.0
    width: float = 0.0
    height: float = 0.0
    heading: float = 0.0
    speed: float = 0.0
    points: list[tuple[float, float]] = field(default_factory=list)

    # -- presentation ------------------------------------------------------

    @property
    def cls(self) -> int:
        return CLASS_BUCKET.get(int(self.type_id), 0)

    @property
    def type_name(self) -> str:
        return type_name(self.type_id)

    @property
    def label(self) -> str:
        return f"{self.type_name} #{self.object_id}"

    @property
    def distance(self) -> float:
        return math.hypot(self.dist_x, self.dist_y)

    @property
    def pixel_size(self) -> tuple[float, float] | None:
        if self.rect is None:
            return None
        left, top, right, bottom = self.rect
        return max(0.0, right - left), max(0.0, bottom - top)

    @property
    def has_pixels(self) -> bool:
        size = self.pixel_size
        return bool(size and size[0] > 1 and size[1] > 1)

    def outline(self) -> list[tuple[float, float]]:
        """Corners in ego coordinates (x forward, y left), heading applied."""
        pts = list(self.points)
        if len(pts) < 3:
            hx, hy = self.length / 2, self.width / 2
            pts = [(hx, hy), (hx, -hy), (-hx, -hy), (-hx, hy)]
        cos_h, sin_h = math.cos(self.heading), math.sin(self.heading)
        return [
            (self.dist_x + px * cos_h - py * sin_h,
             self.dist_y + px * sin_h + py * cos_h)
            for px, py in pts
        ]

    def to_dict(self) -> dict:
        size = self.pixel_size
        return {
            "index": self.index,
            "uid": self.uid,
            "id": self.object_id,
            "label": self.label,
            "channel": self.channel,
            "type": self.type_id,
            "type_name": self.type_name,
            "conf": round(self.conf, 2),
            "rect": [round(v, 1) for v in self.rect] if self.rect else None,
            "rect_norm": [round(v, 4) for v in self.norm_rect] if self.norm_rect else None,
            "pixel_size": [round(v, 1) for v in size] if size else None,
            "length": round(self.length, 3),
            "width": round(self.width, 3),
            "height": round(self.height, 3),
            "dist_x": round(self.dist_x, 3),
            "dist_y": round(self.dist_y, 3),
            "distance": round(self.distance, 3),
            "heading": round(self.heading, 3),
            "speed": round(self.speed, 2),
        }


def _point(point: dict | None) -> tuple[float, float] | None:
    if not isinstance(point, dict):
        return None
    return float(point.get("x", 0.0)), float(point.get("y", 0.0))


def _rect(rect: dict | None) -> tuple[float, float, float, float] | None:
    if not isinstance(rect, dict):
        return None
    left = float(rect.get("left", 0.0))
    top = float(rect.get("top", 0.0))
    right = float(rect.get("right", 0.0))
    bottom = float(rect.get("bottom", 0.0))
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom


def boxes_from_obstacles(
    message: dict,
    channel: str,
    start: int = 0,
    source_size: tuple[float, float] | None = None,
) -> list[PackBox]:
    """Turn a decoded ``ObstacleProto.Obstacles`` into :class:`PackBox` items.

    ``source_size`` is the pixel size of the perception image the boxes are
    expressed in; when given, the geometry is also stored as 0..1 fractions so
    the camera overlay can draw on the (smaller) preview JPEG.
    """
    boxes: list[PackBox] = []
    for obstacle in message.get("obstacle") or []:
        image = obstacle.get("img_info") or {}
        world = obstacle.get("world_info") or {}
        position = world.get("position") or {}
        velocity = world.get("vel") or {}
        polygon = image.get("poly") or {}
        box3d = image.get("box") or {}

        corners = []
        for name in BOX3D_CORNERS:
            point = _point(box3d.get(name))
            if point is not None:
                corners.append(point)

        poly = [p for p in (_point(pt) for pt in polygon.get("pts") or []) if p is not None]
        rect = _rect(image.get("rect"))

        norm_rect = None
        norm_corners: list[tuple[float, float]] = []
        if source_size:
            sw, sh = source_size
            if sw > 0 and sh > 0:
                if rect is not None:
                    norm_rect = (rect[0] / sw, rect[1] / sh, rect[2] / sw, rect[3] / sh)
                norm_corners = [(x / sw, y / sh) for x, y in corners]

        boxes.append(
            PackBox(
                index=start + len(boxes),
                object_id=int(obstacle.get("id", -1)),
                type_id=int(obstacle.get("type", -1)),
                channel=channel,
                uid=int(obstacle.get("id", -1))
                + UID_OFFSET.get((channel, int(obstacle.get("type", -1))), 300_000),
                conf=float(obstacle.get("conf", 0.0)),
                rect=rect,
                corners=corners,
                poly=poly,
                norm_rect=norm_rect,
                norm_corners=norm_corners,
                dist_x=float(position.get("x", 0.0)),
                dist_y=float(position.get("y", 0.0)),
                length=float(world.get("length", 0.0)),
                width=float(world.get("width", 0.0)),
                height=float(world.get("height", 0.0)),
                heading=float(world.get("yaw", 0.0)),
                speed=float(velocity.get("vx", 0.0)),
                points=[
                    p for p in (
                        _point(pt) for pt in (world.get("poly") or {}).get("pts") or []
                    ) if p is not None
                ],
            )
        )
    return boxes


def box_is_valid(box: PackBox) -> bool:
    """Reject placeholders that would draw a zero-size object at the ego.

    Matrix occasionally publishes a ``VehicleFull``/``VehicleRear`` with no
    world dimensions and zero distance.  Those produced the small, misleading
    labels around the ego in the camera and BEV views.  Pixel-only objects are
    still kept when they have a real image box and a non-zero range (traffic
    signs, for example).
    """
    values = (
        box.dist_x, box.dist_y, box.length, box.width, box.height,
        box.heading, box.conf,
    )
    if not all(math.isfinite(float(value)) for value in values):
        return False
    if box.object_id is None or int(box.object_id) < 0:
        return False
    has_world = box.length > 0.05 and box.width > 0.05
    has_pixels = box.has_pixels or len(box.corners) >= 3 or len(box.poly) >= 3
    if not has_world:
        return has_pixels and box.distance > 0.3
    return True


def dedupe_boxes(boxes: list[PackBox]) -> list[PackBox]:
    """Merge the ``VehicleFull``/``VehicleRear`` pair for one track.

    The pack publishes both representations for the same object id.  The full
    box carries the 3D size and is the better one, but a real rear-only detection
    is kept when the full record is missing or invalid.  The result keeps the
    first-seen order so table rows do not jump between frames.
    """
    chosen: dict[tuple[str, int, int], PackBox] = {}
    order: list[tuple[str, int, int]] = []

    def score(box: PackBox):
        pixel = box.pixel_size or (0.0, 0.0)
        return (
            1 if box.type_id == 1 else 0,
            float(box.conf),
            pixel[0] * pixel[1],
            box.length * box.width,
        )

    for box in boxes:
        if not box_is_valid(box):
            continue
        key = (box.channel, int(box.object_id), int(box.cls))
        if key not in chosen:
            chosen[key] = box
            order.append(key)
        elif score(box) > score(chosen[key]):
            chosen[key] = box
    return [chosen[key] for key in order]
