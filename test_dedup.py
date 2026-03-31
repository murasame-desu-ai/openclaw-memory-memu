"""Tests for semantic dedup logic in store_memory()."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
import os


@pytest.fixture(autouse=True)
def _set_env(monkeypatch):
    """Ensure required env vars are set for memu_wrapper import."""
    monkeypatch.setenv("ANTHROPIC_TOKEN", "test-token")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")


@pytest.fixture
def mock_service():
    svc = AsyncMock()
    svc.retrieve = AsyncMock()
    svc.create_memory_item = AsyncMock(return_value={"memory_item": {"id": "new-123"}})
    llm_client = AsyncMock()
    llm_client.chat = AsyncMock(return_value="Mocked summary of the content")
    svc._get_llm_client = MagicMock(return_value=llm_client)
    return svc


@pytest.mark.asyncio
async def test_semantic_dedup_skips_high_score(mock_service):
    """When retrieve returns items with score >= threshold, store is skipped and reinforced."""
    mock_service.retrieve.return_value = {
        "items": [
            {"id": "existing-1", "summary": "User prefers dark mode", "score": 0.92},
        ]
    }

    with patch("memu_wrapper.get_service", return_value=mock_service):
        from memu_wrapper import store_memory
        result = await store_memory(
            "User likes dark mode",
            memory_type="preference",
            categories=["Preferences"],
            skip_judge=True,
        )

    assert result["skipped"] is True
    assert result.get("reinforced") is True
    assert "0.920" in result["reason"]
    # Reinforcement: create_memory_item called once for reinforce, not for new storage
    assert mock_service.create_memory_item.call_count >= 1


@pytest.mark.asyncio
async def test_semantic_dedup_allows_low_score(mock_service):
    """When retrieve returns items with score below threshold, store proceeds."""
    mock_service.retrieve.return_value = {
        "items": [
            {"id": "existing-1", "summary": "Something unrelated", "score": 0.40},
        ]
    }
    mock_service.create_memory_item.return_value = {"memory_item": {"id": "new-456"}}

    with patch("memu_wrapper.get_service", return_value=mock_service):
        from memu_wrapper import store_memory
        result = await store_memory(
            "User's favorite color is blue",
            memory_type="preference",
            categories=["Preferences"],
            skip_judge=True,
        )

    assert result["success"] is True
    assert result["id"] == "new-456"


@pytest.mark.asyncio
async def test_semantic_dedup_no_score_field(mock_service):
    """When retrieve items lack score field, dedup is skipped (no false positives)."""
    mock_service.retrieve.return_value = {
        "items": [
            {"id": "existing-1", "summary": "Some memory without score"},
        ]
    }
    mock_service.create_memory_item.return_value = {"memory_item": {"id": "new-789"}}

    with patch("memu_wrapper.get_service", return_value=mock_service):
        from memu_wrapper import store_memory
        result = await store_memory(
            "A completely new fact",
            memory_type="knowledge",
            categories=["Facts"],
            skip_judge=True,
        )

    assert result["success"] is True


@pytest.mark.asyncio
async def test_semantic_dedup_custom_threshold(mock_service, monkeypatch):
    """DEDUP_THRESHOLD env var controls the threshold."""
    monkeypatch.setenv("DEDUP_THRESHOLD", "0.95")

    # Score 0.92 is below the custom threshold of 0.95 — should NOT be deduped
    mock_service.retrieve.return_value = {
        "items": [
            {"id": "existing-1", "summary": "Similar memory", "score": 0.92},
        ]
    }
    mock_service.create_memory_item.return_value = {"memory_item": {"id": "new-custom"}}

    # Reload module to pick up new env var
    import importlib
    import memu_wrapper
    importlib.reload(memu_wrapper)

    with patch.object(memu_wrapper, "get_service", return_value=mock_service):
        result = await memu_wrapper.store_memory(
            "Some important fact",
            memory_type="knowledge",
            categories=["Facts"],
            skip_judge=True,
        )

    assert result["success"] is True
    assert result["id"] == "new-custom"


@pytest.mark.asyncio
async def test_semantic_dedup_retrieve_failure_is_graceful(mock_service):
    """If retrieve() raises, dedup is skipped and store proceeds."""
    mock_service.retrieve.side_effect = RuntimeError("embedding service down")
    mock_service.create_memory_item.return_value = {"memory_item": {"id": "new-fallback"}}

    with patch("memu_wrapper.get_service", return_value=mock_service):
        from memu_wrapper import store_memory
        result = await store_memory(
            "Important info despite retrieve failure",
            memory_type="knowledge",
            categories=["Facts"],
            skip_judge=True,
        )

    assert result["success"] is True
