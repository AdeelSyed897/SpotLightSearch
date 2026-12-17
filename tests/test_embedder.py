from unittest.mock import Mock

import numpy as np
import pytest

from src.embedder import Embedder


def test_batching_and_conversion(monkeypatch):
    factory = Mock()
    monkeypatch.setattr("src.embedder.TextEmbedding", factory)
    embedder = Embedder()
    factory.assert_called_once_with(model_name="BAAI/bge-small-en-v1.5")
    embed = factory.return_value.embed
    assert embedder.embed_chunks([]) == []
    embed.assert_not_called()
    embed.return_value = iter([np.zeros(384), np.ones(384)])
    assert embedder.embed_chunks(["a", "b"]) == [[0.0] * 384, [1.0] * 384]
    embed.assert_called_once_with(["a", "b"], batch_size=8)


@pytest.mark.slow
def test_real_embeddings():
    vectors = np.asarray(Embedder().embed_chunks(["apartment lease", "garden seeds"]))
    assert vectors.shape == (2, 384)
    assert np.isfinite(vectors).all()
    assert (np.linalg.norm(vectors, axis=1) > 0).all()
    assert not np.allclose(*vectors)
