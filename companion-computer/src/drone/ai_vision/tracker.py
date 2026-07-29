"""Module: drone.ai_vision.tracker

Purpose: Simple IoU-based object tracker to avoid duplicate detections across
consecutive frames. A simplified alternative to ByteTrack for environments
where the full ByteTrack dependency is not available.

For production on the Jetson with ByteTrack available, replace _IoUTracker
with the ByteTrack implementation from the ultralytics package.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

from dataclasses import dataclass, field

import structlog

from drone.ai_vision.inference import Detection, InferenceResult

log = structlog.get_logger(__name__)


@dataclass
class TrackedObject:
    """A detection with a persistent track ID across frames."""

    track_id: int
    class_id: int
    class_name: str
    confidence: float
    bbox_xyxy: tuple[float, float, float, float]
    frames_seen: int = 1
    frames_missed: int = 0
    last_frame_id: int = 0


@dataclass
class TrackerConfig:
    iou_threshold: float = 0.4         # Minimum IoU to associate detection with track
    max_missed_frames: int = 10        # Drop track after this many consecutive misses
    min_hits: int = 2                  # Frames before track is confirmed


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    """Compute Intersection-over-Union of two bounding boxes (xyxy format)."""
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b

    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)

    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0

    intersection = (ix2 - ix1) * (iy2 - iy1)
    area_a = (ax2 - ax1) * (ay2 - ay1)
    area_b = (bx2 - bx1) * (by2 - by1)
    union = area_a + area_b - intersection

    return intersection / union if union > 0 else 0.0


class ObjectTracker:
    """Frame-to-frame object tracker using IoU matching.

    Assigns persistent track IDs to detections across frames, filtering
    out short-lived false positives.

    Example:
        ```python
        tracker = ObjectTracker(TrackerConfig())
        for frame in camera:
            result = inference.infer(frame)
            tracked = tracker.update(result)
            for obj in tracked:
                print(obj.track_id, obj.class_name)
        ```
    """

    def __init__(self, config: TrackerConfig | None = None) -> None:
        self._cfg = config or TrackerConfig()
        self._tracks: dict[int, TrackedObject] = {}
        self._next_id = 1

    def update(self, result: InferenceResult) -> list[TrackedObject]:
        """Update tracks with new detections and return confirmed active tracks.

        Args:
            result: Inference result from YOLOInference.infer().

        Returns:
            List of confirmed tracks (appeared in >= min_hits frames).
        """
        detections = result.detections
        matched_track_ids: set[int] = set()
        unmatched_detections: list[Detection] = []

        # Try to match each detection to an existing track
        for det in detections:
            best_track_id: int | None = None
            best_iou = self._cfg.iou_threshold

            for track_id, track in self._tracks.items():
                if track_id in matched_track_ids:
                    continue
                if track.class_id != det.class_id:
                    continue
                iou = _iou(det.bbox_xyxy, track.bbox_xyxy)
                if iou > best_iou:
                    best_iou = iou
                    best_track_id = track_id

            if best_track_id is not None:
                track = self._tracks[best_track_id]
                track.bbox_xyxy = det.bbox_xyxy
                track.confidence = det.confidence
                track.frames_seen += 1
                track.frames_missed = 0
                track.last_frame_id = result.frame_id
                matched_track_ids.add(best_track_id)
            else:
                unmatched_detections.append(det)

        # Create new tracks for unmatched detections
        for det in unmatched_detections:
            track_id = self._next_id
            self._next_id += 1
            self._tracks[track_id] = TrackedObject(
                track_id=track_id,
                class_id=det.class_id,
                class_name=det.class_name,
                confidence=det.confidence,
                bbox_xyxy=det.bbox_xyxy,
                last_frame_id=result.frame_id,
            )

        # Increment missed count for unmatched tracks
        for track_id, track in self._tracks.items():
            if track_id not in matched_track_ids and track.last_frame_id != result.frame_id:
                track.frames_missed += 1

        # Prune dead tracks
        dead = [tid for tid, t in self._tracks.items() if t.frames_missed > self._cfg.max_missed_frames]
        for tid in dead:
            del self._tracks[tid]

        # Return only confirmed tracks
        confirmed = [
            t for t in self._tracks.values()
            if t.frames_seen >= self._cfg.min_hits and t.frames_missed == 0
        ]

        log.debug(
            "tracker_update",
            detections=len(detections),
            active_tracks=len(self._tracks),
            confirmed=len(confirmed),
        )
        return confirmed

    def reset(self) -> None:
        """Clear all tracks (call between missions)."""
        self._tracks.clear()
        self._next_id = 1

    @property
    def active_track_count(self) -> int:
        return len(self._tracks)
