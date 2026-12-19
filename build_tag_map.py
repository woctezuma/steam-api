from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg as FigureCanvas
from matplotlib.figure import Figure

from analyze_steam_database import get_steam_database, normalize_tag_id
from steam_client import SteamAPIError, SteamClient


def normalize_tag_mapping(dictionary: Mapping[Any, str]) -> dict[int, str]:
    normalized: dict[int, str] = {}
    for raw_tag_id, description in dictionary.items():
        tag_id = normalize_tag_id(raw_tag_id)
        if not isinstance(description, str) or not description:
            raise ValueError(f"Tag {tag_id} must have a non-empty description")
        normalized[tag_id] = description
    return normalized


def preprocess_data(
    steam_database: Mapping[str, Any],
    categories_dict: Mapping[Any, str],
    genres_dict: Mapping[Any, str],
) -> tuple[np.ndarray, list[str]]:
    categories = normalize_tag_mapping(categories_dict)
    genres = normalize_tag_mapping(genres_dict)
    entries = [
        *(("category", tag_id, description) for tag_id, description in categories.items()),
        *(("genre", tag_id, description) for tag_id, description in genres.items()),
    ]
    entries.sort(key=lambda entry: (entry[2], entry[0], entry[1]))
    num_games = len(steam_database)
    if num_games < 2:
        raise ValueError("At least two games are required to build a tag map")
    matrix = np.zeros((len(entries), num_games), dtype=float)
    row_by_id = {(kind, tag_id): index for index, (kind, tag_id, _) in enumerate(entries)}
    for column, record in enumerate(steam_database.values()):
        if not isinstance(record, Mapping):
            raise ValueError("Every game record must be an object")
        current_tags: set[tuple[str, int]] = set()
        for kind, field, mapping in (
            ("category", "categories", categories),
            ("genre", "genres", genres),
        ):
            for raw_tag_id in record.get(field, []):
                tag_id = normalize_tag_id(raw_tag_id)
                if tag_id in mapping:
                    current_tags.add((kind, tag_id))
        for tag_key in current_tags:
            matrix[row_by_id[tag_key], column] = 1
    variable_rows = np.ptp(matrix, axis=1) > 0 if entries else np.asarray([], dtype=bool)
    matrix = matrix[variable_rows]
    labels = [entry[2] for entry, keep in zip(entries, variable_rows) if keep]
    if not len(labels):
        raise ValueError("No variable tags are available for correlation embedding")
    return matrix, labels


def validate_embedding_values(X: Any, str_list: Sequence[str]) -> np.ndarray:
    values = np.asarray(X, dtype=float)
    if values.ndim != 2 or values.shape[1] != 2 or not len(values):
        raise ValueError("Embedding must be a non-empty array with shape (n, 2)")
    if len(str_list) != len(values):
        raise ValueError("Embedding rows and labels must have matching lengths")
    if not np.all(np.isfinite(values)):
        raise ValueError("Embedding values must be finite")
    return values


def scale_embedding(values: np.ndarray) -> np.ndarray:
    minima = np.min(values, axis=0)
    spans = np.ptp(values, axis=0)
    scaled = np.zeros_like(values)
    np.divide(values - minima, spans, out=scaled, where=spans != 0)
    scaled[:, spans == 0] = 0.5
    return scaled


def plot_embedding(
    X: Any,
    str_list: Sequence[str],
    base_plot_filename: str | Path | None = None,
    title: str | None = None,
    highlighted_tags: Sequence[str] | None = None,
    delta_font: float = 0.003,
) -> None:
    values = scale_embedding(validate_embedding_values(X, str_list))
    highlighted = set(highlighted_tags or [])
    fig = Figure(dpi=600)
    FigureCanvas(fig)
    try:
        ax = fig.add_subplot(111)
        ax.scatter(values[:, 0], values[:, 1])
        ax.axis("off")
        for index, (label, x, y) in enumerate(zip(str_list, values[:, 0], values[:, 1])):
            dx, dy = 1.0, 1.0
            if len(values) > 1:
                distances = values - np.asarray([x, y])
                distances[index] = np.inf
                nearest = int(np.argmin(np.linalg.norm(distances, axis=1)))
                dx, dy = distances[nearest]
            horizontal = "left" if dx >= 0 else "right"
            vertical = "bottom" if dy >= 0 else "top"
            x += delta_font if dx >= 0 else -delta_font
            y += delta_font if dy >= 0 else -delta_font
            ax.text(
                x,
                y,
                label,
                color="red" if label in highlighted else "black",
                horizontalalignment=horizontal,
                verticalalignment=vertical,
                fontdict={
                    "family": "serif",
                    "weight": "normal",
                    "size": "xx-small",
                    "stretch": "condensed",
                },
            )
        ax.set_xticks([])
        ax.set_yticks([])
        if title is not None:
            ax.set_title(title)
        if base_plot_filename is not None:
            output_path = Path(base_plot_filename)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            fig.savefig(output_path, bbox_inches="tight")
    finally:
        fig.clear()


def display_tag_map(
    embedding: Any,
    tags_list: Sequence[str],
    base_plot_filename: str | Path | None = None,
    my_title: str | None = None,
    highlighted_tags: Sequence[str] | None = None,
) -> None:
    highlighted = list(highlighted_tags or [])
    if not highlighted:
        highlighted = [
            "Early Access",
            "Free to Play",
            "In-App Purchases",
            "Steam Trading Cards",
            "Violent",
            "Gore",
        ]
    plot_embedding(embedding, tags_list, base_plot_filename, my_title, highlighted)


def validate_tag_matrix(tag_joint_game_matrix: Any) -> np.ndarray:
    matrix = np.asarray(tag_joint_game_matrix, dtype=float)
    if matrix.ndim != 2 or min(matrix.shape) < 2:
        raise ValueError("Tag matrix must have at least two rows and two columns")
    if not np.all(np.isfinite(matrix)):
        raise ValueError("Tag matrix values must be finite")
    if np.any(np.ptp(matrix, axis=1) == 0):
        raise ValueError("Correlation embedding requires non-constant tag rows")
    return matrix


def compute_tag_map(tag_joint_game_matrix: Any, embedding_name: str = "t-SNE") -> np.ndarray:
    method = embedding_name.casefold()
    if method not in {"t-sne", "umap", "u-map"}:
        raise ValueError(f"Unknown embedding method: {embedding_name}")
    matrix = validate_tag_matrix(tag_joint_game_matrix)
    num_samples = matrix.shape[0]
    if method == "t-sne":
        from sklearn.manifold import TSNE

        embedding = TSNE(
            n_components=2,
            perplexity=min(30.0, float(num_samples - 1)),
            random_state=0,
            verbose=0,
            init="pca",
            metric="correlation",
        )
    else:
        import umap

        embedding = umap.UMAP(
            n_neighbors=min(20, num_samples - 1),
            min_dist=0.15,
            metric="correlation",
            random_state=0,
            verbose=False,
        )
    return embedding.fit_transform(matrix)


def main(
    data_dir: str | Path = Path("data"),
    output_dir: str | Path = Path("."),
    method_name: str = "t-SNE",
    client: SteamClient | None = None,
    verbosity: bool = False,
) -> bool:
    active_client = client or SteamClient(data_dir=Path(data_dir))
    steam_database, categories, genres = get_steam_database(verbosity, active_client)
    joint_matrix, tags_list = preprocess_data(steam_database, categories, genres)
    tag_embedding = compute_tag_map(joint_matrix, embedding_name=method_name)
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    display_tag_map(
        tag_embedding,
        tags_list,
        output_path / "tag_map.png",
        f"{method_name} plot of categories (in black) and genres (in red)",
        list(genres.values()),
    )
    return True


def cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a 2D map of Steam categories and genres")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, default=Path("."))
    parser.add_argument("--method", choices=("t-SNE", "UMAP"), default="t-SNE")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    try:
        success = main(
            data_dir=args.data_dir,
            output_dir=args.output_dir,
            method_name=args.method,
            verbosity=not args.quiet,
        )
    except (SteamAPIError, OSError, ValueError) as exc:
        print(f"Tag-map generation failed: {exc}", file=sys.stderr)
        return 1
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(cli())
