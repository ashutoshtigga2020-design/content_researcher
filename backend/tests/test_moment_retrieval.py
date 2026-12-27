"""Unit tests for Stage 2 smoothing, NMS, boolean AND/OR fusion, and GroundingResult merging."""

import numpy as np
import pytest
from pydantic import ValidationError

from app.models.moment import GroundingResult, MatchedMoment
from app.services.moment_retriever import (
    fuse_clause_scores,
    merge_overlapping_moments,
    parse_boolean_query,
    select_nms_windows,
    smooth_scores_moving_average,
)


def test_moving_average_smoother_and_nms_window_extraction() -> None:
    """3-second moving-average smoother + NMS extracts non-overlapping peaks expanded by +-15s."""
    # 120-second timeline with two distinct peaks around t=25s and t=85s
    raw = np.zeros(120, dtype=np.float32)
    raw[23:28] = 0.9
    raw[83:88] = 0.85

    smoothed = smooth_scores_moving_average(raw, window_sec=3.0, fps=1.0)
    assert smoothed.shape == raw.shape
    assert smoothed[25] > 0.85
    assert smoothed[85] > 0.80

    windows = select_nms_windows(
        smoothed,
        duration_sec=120.0,
        fps=1.0,
        top_k=3,
        expand_sec=15.0,
        min_separation_sec=15.0,
    )
    assert len(windows) >= 2
    assert windows[0].start_sec <= 25.0 <= windows[0].end_sec
    assert windows[0].end_sec - windows[0].start_sec == pytest.approx(30.0, abs=1.0)
    assert windows[1].start_sec <= 85.0 <= windows[1].end_sec


def test_boolean_query_parsing_and_and_or_score_fusion() -> None:
    """Verify AUTO/AND/OR parsing and AND (min) vs OR (max) multi-clause score fusion."""
    clauses_and, mode_and = parse_boolean_query("person running AND red jacket", "AUTO")
    assert mode_and == "AND"
    assert clauses_and == ["person running", "red jacket"]

    clauses_or, mode_or = parse_boolean_query("person running OR person eating", "AUTO")
    assert mode_or == "OR"
    assert clauses_or == ["person running", "person eating"]

    # Clause A high at [2..4], Clause B high at [3..6] -> AND peaks at [3..4], OR high across [2..6]
    a = np.array([0.1, 0.1, 0.9, 0.9, 0.9, 0.1, 0.1], dtype=np.float32)
    b = np.array([0.1, 0.1, 0.1, 0.8, 0.8, 0.8, 0.8], dtype=np.float32)

    fused_and = fuse_clause_scores([a, b], "AND")
    fused_or = fuse_clause_scores([a, b], "OR")

    assert fused_and[2] == pytest.approx(0.1)
    assert fused_and[3] == pytest.approx(0.8)
    assert fused_and[5] == pytest.approx(0.1)

    assert fused_or[2] == pytest.approx(0.9)
    assert fused_or[5] == pytest.approx(0.8)


def test_grounding_result_validation_and_overlapping_moment_merging() -> None:
    """GroundingResult enforces strict Pydantic v2 bounds and merges overlapping intervals."""
    gr = GroundingResult.model_validate(
        {
            "query": "red scene",
            "window_start_sec": 0.0,
            "window_end_sec": 15.0,
            "moments": [
                {
                    "start_sec": 5.0,
                    "end_sec": 8.0,
                    "confidence": 0.92,
                    "action_verified": True,
                    "description": "Red frame sequence starts",
                }
            ],
        }
    )
    assert len(gr.moments) == 1
    assert gr.moments[0].confidence == 0.92

    with pytest.raises(ValidationError):
        MatchedMoment(
            start_sec=1.0,
            end_sec=2.0,
            confidence=1.5,  # out of 0.0-1.0 range
            action_verified=True,
            description="Invalid confidence",
        )

    merged = merge_overlapping_moments(
        [
            MatchedMoment(
                start_sec=5.0,
                end_sec=7.5,
                confidence=0.80,
                action_verified=True,
                description="First half",
            ),
            MatchedMoment(
                start_sec=7.2,
                end_sec=10.0,
                confidence=0.95,
                action_verified=True,
                description="Second half of red segment",
            ),
            MatchedMoment(
                start_sec=20.0,
                end_sec=23.0,
                confidence=0.70,
                action_verified=False,
                description="Separate later moment",
            ),
        ]
    )
    assert len(merged) == 2
    assert merged[0].start_sec == 5.0
    assert merged[0].end_sec == 10.0
    assert merged[0].confidence == 0.95
    assert merged[1].start_sec == 20.0
