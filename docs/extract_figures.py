"""Copy the figures of the demo notebook to assets/img (run after executing the notebook)."""
import base64
import json
from pathlib import Path

DOCS = Path(__file__).resolve().parent
# (cell, figure within the cell) -> file name
FIGURES = {
    (2, 0): "load_curve",
    (3, 1): "load_events",
    (5, 0): "runtime",
    (6, 0): "power",
    (7, 0): "voltage_loading",
    (8, 0): "violations_load_drop",
    (8, 1): "violations_load_return",
    (8, 2): "violations_generator_outage",
    (8, 3): "violations_generator_return",
    (8, 4): "violations_line_outage",
    (8, 5): "violations_transformer_outage",
    (8, 6): "violations_line_return",
    (8, 7): "violations_transformer_return",
}

cells = json.loads((DOCS.parent / "notebook" / "demo_case1354.ipynb").read_text())["cells"]
for (cell, i), name in FIGURES.items():
    figures = [o["data"]["image/png"] for o in cells[cell]["outputs"] if "image/png" in o.get("data", {})]
    (DOCS / "assets" / "img" / f"{name}.png").write_bytes(base64.b64decode(figures[i]))
