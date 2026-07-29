"""Unit tests for the vision layer that needs no trained model or GPU.

`inference.py` and `camera_node.py` require Ultralytics/TensorRT and a physical
camera, so they stay out of scope here (see docs/09-field-test-checklist.md).
Tracking and pest classification are pure logic and decide what actually gets
sprayed, so they are tested.
"""

from __future__ import annotations

import pytest
from drone.ai_vision.inference import Detection, InferenceResult
from drone.ai_vision.pest_classifier import (
    PEST_REGISTRY,
    PestClassifier,
    PestSeverity,
)
from drone.ai_vision.tracker import ObjectTracker, TrackerConfig, _iou

# CI selects unit tests by marker (pytest -m unit).
pytestmark = pytest.mark.unit


def _detection(
    class_id: int = 0,
    box: tuple[float, float, float, float] = (100, 100, 200, 200),
    confidence: float = 0.9,
) -> Detection:
    return Detection(
        class_id=class_id,
        class_name=f"class_{class_id}",
        confidence=confidence,
        bbox_xyxy=box,
    )


def _result(frame_id: int, detections: list[Detection]) -> InferenceResult:
    return InferenceResult(
        frame_id=frame_id,
        timestamp_s=float(frame_id) / 30.0,
        inference_time_ms=12.0,
        detections=detections,
    )


class TestIoU:
    def test_identical_boxes_score_one(self) -> None:
        assert _iou((0, 0, 10, 10), (0, 0, 10, 10)) == pytest.approx(1.0)

    def test_disjoint_boxes_score_zero(self) -> None:
        assert _iou((0, 0, 10, 10), (20, 20, 30, 30)) == 0.0

    def test_touching_edges_score_zero(self) -> None:
        assert _iou((0, 0, 10, 10), (10, 0, 20, 10)) == 0.0

    def test_half_overlap(self) -> None:
        # Intersection 50, union 150.
        assert _iou((0, 0, 10, 10), (5, 0, 15, 10)) == pytest.approx(50 / 150)


class TestObjectTracker:
    def test_a_single_frame_detection_is_not_yet_confirmed(self) -> None:
        """min_hits exists to suppress single-frame false positives — a one-frame
        blob must not trigger a spray decision."""
        tracker = ObjectTracker(TrackerConfig(min_hits=2))

        confirmed = tracker.update(_result(1, [_detection()]))

        assert confirmed == []
        assert tracker.active_track_count == 1

    def test_a_detection_seen_twice_is_confirmed_with_a_stable_id(self) -> None:
        tracker = ObjectTracker(TrackerConfig(min_hits=2))

        tracker.update(_result(1, [_detection(box=(100, 100, 200, 200))]))
        confirmed = tracker.update(_result(2, [_detection(box=(102, 101, 202, 201))]))

        assert len(confirmed) == 1
        assert confirmed[0].frames_seen == 2
        first_id = confirmed[0].track_id

        again = tracker.update(_result(3, [_detection(box=(104, 102, 204, 202))]))
        assert again[0].track_id == first_id, "track ID changed for the same object"

    def test_the_same_pest_across_frames_is_not_counted_twice(self) -> None:
        """The reason the tracker exists: without it, a pest visible in 30 frames
        is 30 detections and the field gets sprayed 30 times."""
        tracker = ObjectTracker(TrackerConfig(min_hits=2))

        for frame_id in range(1, 11):
            confirmed = tracker.update(
                _result(frame_id, [_detection(box=(100 + frame_id, 100, 200 + frame_id, 200))])
            )

        assert len(confirmed) == 1
        assert tracker.active_track_count == 1

    def test_two_distant_objects_get_distinct_tracks(self) -> None:
        tracker = ObjectTracker(TrackerConfig(min_hits=1))

        confirmed = tracker.update(
            _result(1, [_detection(box=(0, 0, 50, 50)), _detection(box=(400, 400, 450, 450))])
        )

        assert len({track.track_id for track in confirmed}) == 2

    def test_different_classes_are_never_associated(self) -> None:
        """A palm weevil box overlapping a rust box must not inherit its track —
        the two carry different spray multipliers."""
        tracker = ObjectTracker(TrackerConfig(min_hits=1))

        tracker.update(_result(1, [_detection(class_id=0, box=(100, 100, 200, 200))]))
        confirmed = tracker.update(_result(2, [_detection(class_id=2, box=(100, 100, 200, 200))]))

        assert tracker.active_track_count == 2
        assert len(confirmed) == 1
        assert confirmed[0].class_id == 2

    def test_a_track_is_dropped_after_too_many_missed_frames(self) -> None:
        tracker = ObjectTracker(TrackerConfig(min_hits=1, max_missed_frames=3))
        tracker.update(_result(1, [_detection()]))

        for frame_id in range(2, 8):
            tracker.update(_result(frame_id, []))

        assert tracker.active_track_count == 0

    def test_a_briefly_occluded_track_survives(self) -> None:
        tracker = ObjectTracker(TrackerConfig(min_hits=2, max_missed_frames=5))
        tracker.update(_result(1, [_detection()]))
        tracker.update(_result(2, [_detection()]))

        tracker.update(_result(3, []))  # occluded for one frame
        confirmed = tracker.update(_result(4, [_detection()]))

        assert len(confirmed) == 1
        assert confirmed[0].frames_missed == 0

    def test_a_low_iou_match_starts_a_new_track(self) -> None:
        tracker = ObjectTracker(TrackerConfig(min_hits=1, iou_threshold=0.5))
        tracker.update(_result(1, [_detection(box=(0, 0, 100, 100))]))

        tracker.update(_result(2, [_detection(box=(90, 90, 190, 190))]))

        assert tracker.active_track_count == 2

    def test_reset_clears_tracks_and_ids(self) -> None:
        tracker = ObjectTracker(TrackerConfig(min_hits=1))
        tracker.update(_result(1, [_detection()]))

        tracker.reset()

        assert tracker.active_track_count == 0
        confirmed = tracker.update(_result(2, [_detection()]))
        assert confirmed[0].track_id == 1

    def test_an_empty_frame_is_handled(self) -> None:
        assert ObjectTracker().update(_result(1, [])) == []


class TestPestClassifier:
    def test_known_class_maps_to_a_pest(self) -> None:
        pest = PestClassifier().classify(class_id=0, confidence=0.9)

        assert pest is not None
        assert pest.pest_id == "red_palm_weevil"
        assert pest.severity is PestSeverity.CRITICAL

    def test_unknown_class_returns_none(self) -> None:
        assert PestClassifier().classify(class_id=999, confidence=0.9) is None

    def test_low_confidence_detection_is_discarded(self) -> None:
        """Below the confidence floor a detection must not drive a spray
        decision, even for a known pest class."""
        assert PestClassifier().classify(class_id=0, confidence=0.2) is None

    def test_max_severity_picks_the_worst_pest_present(self) -> None:
        classifier = PestClassifier()

        severity = classifier.max_severity_from_detections([(5, 0.9), (0, 0.9)])

        assert severity is PestSeverity.CRITICAL

    def test_max_severity_of_nothing_is_none(self) -> None:
        assert PestClassifier().max_severity_from_detections([]) is None
        assert PestClassifier().max_severity_from_detections([(999, 0.9)]) is None

    def test_rate_multiplier_takes_the_highest_requirement(self) -> None:
        classifier = PestClassifier()

        multiplier = classifier.recommended_rate_multiplier([(5, 0.9), (1, 0.9)])

        assert multiplier == pytest.approx(0.8)

    def test_rate_multiplier_is_zero_when_nothing_is_confidently_detected(self) -> None:
        """No confident detection means no chemical — the default must be off."""
        classifier = PestClassifier()

        assert classifier.recommended_rate_multiplier([]) == 0.0
        assert classifier.recommended_rate_multiplier([(0, 0.1)]) == 0.0

    def test_registry_entries_are_well_formed(self) -> None:
        seen_class_ids: set[int] = set()
        for category in PEST_REGISTRY:
            assert category.pest_id
            assert category.common_name
            assert category.arabic_name, f"{category.pest_id} has no Arabic name"
            assert 0.0 <= category.spray_rate_multiplier <= 1.0
            assert category.yolo_class_ids
            # A class ID mapping to two pests would make classification ambiguous.
            overlap = seen_class_ids & set(category.yolo_class_ids)
            assert not overlap, f"class id {overlap} is claimed by two pests"
            seen_class_ids |= set(category.yolo_class_ids)

    def test_a_custom_registry_replaces_the_default(self) -> None:
        classifier = PestClassifier(registry=[PEST_REGISTRY[0]])

        assert classifier.classify(class_id=1, confidence=0.9) is None
        assert len(classifier.all_categories()) == 1
