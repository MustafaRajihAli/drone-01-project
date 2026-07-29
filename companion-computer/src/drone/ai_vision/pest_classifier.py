"""Module: drone.ai_vision.pest_classifier

Purpose: Map raw YOLO class IDs to structured pest categories relevant to
Iraqi agriculture. Provides severity scoring for spray decision-making.

Known pests targeted:
    - Red Palm Weevil (Rhynchophorus ferrugineus) — critical date palm pest
    - Dubas Bug (Ommatissus lybicus) — date palm
    - Yellow Rust (Puccinia striiformis) — wheat
    - Stem Rust (Puccinia graminis) — wheat/barley
    - Rice Blast (Magnaporthe oryzae) — rice
    - Aphids (various species) — general
    - Whitefly — general

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import ClassVar


class PestSeverity(Enum):
    LOW = 1       # Monitor, no spray needed
    MEDIUM = 2    # Spray at 50% rate
    HIGH = 3      # Spray at full rate
    CRITICAL = 4  # Spray + notify operator immediately


@dataclass(frozen=True)
class PestCategory:
    """Classification of a detected pest."""

    pest_id: str               # Unique identifier
    common_name: str           # English common name
    arabic_name: str           # Arabic common name
    crop: str                  # Primary affected crop
    severity: PestSeverity
    spray_rate_multiplier: float  # 0.5 = 50% of base rate, 1.0 = full rate
    yolo_class_ids: tuple[int, ...]  # Which YOLO class IDs map to this pest


# Registry of all known pests in the Iraq agricultural context
PEST_REGISTRY: list[PestCategory] = [
    PestCategory(
        pest_id="red_palm_weevil",
        common_name="Red Palm Weevil",
        arabic_name="سوسة النخيل الحمراء",
        crop="date_palm",
        severity=PestSeverity.CRITICAL,
        spray_rate_multiplier=1.0,
        yolo_class_ids=(0,),
    ),
    PestCategory(
        pest_id="dubas_bug",
        common_name="Dubas Bug",
        arabic_name="حشرة دوباس",
        crop="date_palm",
        severity=PestSeverity.HIGH,
        spray_rate_multiplier=0.8,
        yolo_class_ids=(1,),
    ),
    PestCategory(
        pest_id="yellow_rust",
        common_name="Yellow Rust",
        arabic_name="الصدأ الأصفر",
        crop="wheat",
        severity=PestSeverity.HIGH,
        spray_rate_multiplier=1.0,
        yolo_class_ids=(2,),
    ),
    PestCategory(
        pest_id="stem_rust",
        common_name="Stem Rust",
        arabic_name="صدأ الساق",
        crop="wheat",
        severity=PestSeverity.HIGH,
        spray_rate_multiplier=1.0,
        yolo_class_ids=(3,),
    ),
    PestCategory(
        pest_id="rice_blast",
        common_name="Rice Blast",
        arabic_name="لفحة الأرز",
        crop="rice",
        severity=PestSeverity.HIGH,
        spray_rate_multiplier=0.9,
        yolo_class_ids=(4,),
    ),
    PestCategory(
        pest_id="aphids",
        common_name="Aphids",
        arabic_name="حشرات المن",
        crop="general",
        severity=PestSeverity.MEDIUM,
        spray_rate_multiplier=0.6,
        yolo_class_ids=(5,),
    ),
    PestCategory(
        pest_id="whitefly",
        common_name="Whitefly",
        arabic_name="الذبابة البيضاء",
        crop="general",
        severity=PestSeverity.MEDIUM,
        spray_rate_multiplier=0.5,
        yolo_class_ids=(6,),
    ),
]


class PestClassifier:
    """Map YOLO detections to structured pest categories.

    Example:
        ```python
        classifier = PestClassifier()
        pest = classifier.classify(class_id=0, confidence=0.87)
        print(pest.common_name, pest.severity, pest.spray_rate_multiplier)
        ```
    """

    def __init__(self, registry: list[PestCategory] | None = None) -> None:
        self._registry = registry or PEST_REGISTRY
        self._id_map: dict[int, PestCategory] = {}
        for category in self._registry:
            for class_id in category.yolo_class_ids:
                self._id_map[class_id] = category

    def classify(self, class_id: int, confidence: float = 1.0) -> PestCategory | None:
        """Look up the pest category for a given YOLO class ID.

        Args:
            class_id: YOLO model class ID.
            confidence: Detection confidence (0–1). Below 0.45 → ignore.

        Returns:
            PestCategory or None if class_id is unknown.
        """
        if confidence < 0.45:
            return None
        return self._id_map.get(class_id)

    def max_severity_from_detections(
        self,
        detections: list[tuple[int, float]],  # (class_id, confidence)
    ) -> PestSeverity | None:
        """Return the highest severity pest found in a set of detections."""
        max_sev: PestSeverity | None = None
        for class_id, conf in detections:
            cat = self.classify(class_id, conf)
            if cat is None:
                continue
            if max_sev is None or cat.severity.value > max_sev.value:
                max_sev = cat.severity
        return max_sev

    def recommended_rate_multiplier(
        self,
        detections: list[tuple[int, float]],
    ) -> float:
        """Return the highest recommended spray rate multiplier from detections."""
        multiplier = 0.0
        for class_id, conf in detections:
            cat = self.classify(class_id, conf)
            if cat is not None:
                multiplier = max(multiplier, cat.spray_rate_multiplier)
        return multiplier

    def all_categories(self) -> list[PestCategory]:
        return list(self._registry)
