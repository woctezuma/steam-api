from __future__ import annotations

import sys
from unittest import mock

import numpy as np
import pytest

import build_tag_map as tag_map


def test_preprocess_keeps_duplicate_descriptions_independent():
    database = {
        "10": {"categories": [1], "genres": []},
        "20": {"categories": [2], "genres": []},
    }
    matrix, labels = tag_map.preprocess_data(database, {"1": "Same", "2": "Same"}, {})
    assert labels == ["Same", "Same"]
    assert matrix.tolist() == [[1, 0], [0, 1]]


def test_preprocess_filters_constant_and_unused_tags():
    database = {
        "10": {"categories": [1, 2], "genres": []},
        "20": {"categories": [1], "genres": [1]},
        "30": {"categories": [1], "genres": []},
    }
    matrix, labels = tag_map.preprocess_data(
        database,
        {"1": "Constant", "2": "Variable", "3": "Unused"},
        {"1": "Genre"},
    )
    assert set(labels) == {"Variable", "Genre"}
    assert matrix.shape == (2, 3)


def test_preprocess_counts_duplicate_game_tags_once():
    database = {
        "10": {"categories": [1, 1], "genres": []},
        "20": {"categories": [], "genres": []},
        "30": {"categories": [2], "genres": []},
    }
    matrix, _ = tag_map.preprocess_data(database, {"1": "One", "2": "Two"}, {})
    assert matrix.sum() == 2
    assert set(np.unique(matrix)) == {0, 1}


def test_preprocess_rejects_insufficient_or_constant_data():
    with pytest.raises(ValueError, match="At least two games"):
        tag_map.preprocess_data({"10": {"categories": [], "genres": []}}, {}, {})
    database = {
        "10": {"categories": [1], "genres": []},
        "20": {"categories": [1], "genres": []},
    }
    with pytest.raises(ValueError, match="No variable tags"):
        tag_map.preprocess_data(database, {"1": "Constant"}, {})


def test_normalize_tag_mapping_rejects_invalid_values():
    with pytest.raises(ValueError):
        tag_map.normalize_tag_mapping({"1": ""})
    with pytest.raises(ValueError):
        tag_map.normalize_tag_mapping({"invalid": "Tag"})


def test_scale_embedding_handles_constant_dimensions():
    scaled = tag_map.scale_embedding(np.asarray([[1.0, 0.0], [1.0, 1.0]]))
    assert scaled.tolist() == [[0.5, 0], [0.5, 1]]
    assert np.all(np.isfinite(scaled))


def test_plot_embedding_handles_constant_dimensions(tmp_path):
    output = tmp_path / "embedding.png"
    tag_map.plot_embedding([[1, 0], [1, 1]], ["A", "B"], output)
    assert output.exists()


def test_plot_embedding_validates_inputs():
    with pytest.raises(ValueError, match="matching lengths"):
        tag_map.plot_embedding([[0, 0]], [])
    with pytest.raises(ValueError, match="shape"):
        tag_map.plot_embedding([[0, 1, 2]], ["A"])
    with pytest.raises(ValueError, match="finite"):
        tag_map.plot_embedding([[np.nan, 0]], ["A"])


def test_compute_tag_map_rejects_unknown_methods_and_constant_rows():
    with pytest.raises(ValueError, match="Unknown embedding"):
        tag_map.compute_tag_map(None, "typo")
    with pytest.raises(ValueError, match="non-constant"):
        tag_map.compute_tag_map([[1, 1], [1, 1]])
    with pytest.raises(ValueError, match="at least two"):
        tag_map.compute_tag_map([[1]])


def test_tsne_is_deterministic_for_small_valid_matrix():
    matrix = np.asarray([[1, 0, 1], [0, 1, 1], [1, 1, 0]], dtype=float)
    first = tag_map.compute_tag_map(matrix, "t-SNE")
    second = tag_map.compute_tag_map(matrix, "t-SNE")
    assert first.shape == (3, 2)
    assert np.allclose(first, second)


def test_umap_is_lazy_seeded_and_uses_valid_neighbor_count():
    matrix = np.asarray([[1, 0, 1], [0, 1, 1], [1, 1, 0]], dtype=float)
    fake_umap = mock.Mock()
    fake_umap.UMAP.return_value.fit_transform.return_value = np.zeros((3, 2))
    with mock.patch.dict(sys.modules, {"umap": fake_umap}):
        result = tag_map.compute_tag_map(matrix, "UMAP")
    assert result.shape == (3, 2)
    kwargs = fake_umap.UMAP.call_args.kwargs
    assert kwargs["random_state"] == 0
    assert kwargs["n_neighbors"] == 2


def test_main_uses_injected_output_and_method(client, aggregated_data, tmp_path):
    def fake_compute(matrix, embedding_name):
        assert embedding_name == "UMAP"
        return np.zeros((matrix.shape[0], 2))

    with mock.patch.object(tag_map, "compute_tag_map", side_effect=fake_compute):
        success = tag_map.main(
            client=client,
            output_dir=tmp_path,
            method_name="UMAP",
            verbosity=False,
        )
    assert success
    assert (tmp_path / "tag_map.png").exists()


def test_cli_maps_main_result_to_exit_code(tmp_path):
    with mock.patch.object(tag_map, "main", return_value=True) as main:
        assert tag_map.cli(["--output-dir", str(tmp_path), "--method", "UMAP", "--quiet"]) == 0
    assert main.call_args.kwargs["method_name"] == "UMAP"
    assert main.call_args.kwargs["output_dir"] == tmp_path
    with mock.patch.object(tag_map, "main", return_value=False):
        assert tag_map.cli([]) == 1
