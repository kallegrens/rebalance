"""Small server-side SVG chart geometry helpers."""

from __future__ import annotations

from typing import Any


def build_chart(
    series: list[dict[str, Any]],
    thresholds: list[dict[str, Any]] | None = None,
    *,
    width: int = 640,
    height: int = 150,
    padding: int = 14,
) -> dict[str, Any]:
    points = [
        (item.get("date"), float(item["value"]))
        for item in series or []
        if item.get("value") is not None
    ]
    thresholds = thresholds or []
    if not points:
        return {
            "width": width,
            "height": height,
            "path": "",
            "area": "",
            "thresholds": [],
            "min": None,
            "max": None,
            "first_date": None,
            "last_date": None,
            "last_value": None,
        }

    values = [value for _date, value in points]
    threshold_values = [
        float(item["value"]) for item in thresholds if item.get("value") is not None
    ]
    all_values = values + threshold_values
    low = min(all_values)
    high = max(all_values)
    if abs(high - low) < 1e-9:
        high = low + 1.0
    # Add a small vertical margin.
    span = high - low
    low -= span * 0.08
    high += span * 0.08

    plot_width = width - padding * 2
    plot_height = height - padding * 2
    count = len(points)
    coords = []
    for index, (_date, value) in enumerate(points):
        x = padding + (plot_width * index / max(1, count - 1))
        y = padding + (high - value) / (high - low) * plot_height
        coords.append((x, y))

    path = " ".join(
        f"{'M' if index == 0 else 'L'} {x:.2f} {y:.2f}"
        for index, (x, y) in enumerate(coords)
    )
    area = (
        f"M {coords[0][0]:.2f} {height - padding:.2f} "
        + " ".join(f"L {x:.2f} {y:.2f}" for x, y in coords)
        + f" L {coords[-1][0]:.2f} {height - padding:.2f} Z"
    )

    threshold_lines = []
    for item in thresholds:
        value = item.get("value")
        if value is None:
            continue
        y = padding + (high - float(value)) / (high - low) * plot_height
        threshold_lines.append(
            {
                "label": item.get("label", ""),
                "value": float(value),
                "y": y,
                "kind": item.get("kind", "neutral"),
            }
        )

    return {
        "width": width,
        "height": height,
        "path": path,
        "area": area,
        "thresholds": threshold_lines,
        "min": low,
        "max": high,
        "first_date": points[0][0],
        "last_date": points[-1][0],
        "last_value": points[-1][1],
        "padding": padding,
    }
