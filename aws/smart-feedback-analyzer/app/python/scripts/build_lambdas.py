"""Deterministic builder that packages the 3 stdlib+boto3 Lambda handlers into lab-root build/."""

from __future__ import annotations

import zipfile
from pathlib import Path

LAB_ROOT = Path(__file__).resolve().parents[3]
HANDLERS_DIR = Path(__file__).resolve().parents[1] / "src" / "feedback_analyzer" / "handlers"
BUILD_DIR = LAB_ROOT / "build"

LAMBDAS = {
    "feedback-processor.zip": HANDLERS_DIR / "feedback_processor.py",
    "multimodal-intake.zip": HANDLERS_DIR / "multimodal_intake.py",
    "lex-fulfillment.zip": HANDLERS_DIR / "lex_fulfillment.py",
}


def build_all() -> list[Path]:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    built: list[Path] = []
    for zip_name, src_path in LAMBDAS.items():
        if not src_path.exists():
            raise FileNotFoundError(f"Missing Lambda source: {src_path}")
        out_path = BUILD_DIR / zip_name
        with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            info = zipfile.ZipInfo(src_path.name)
            info.date_time = (2026, 1, 1, 0, 0, 0)
            info.external_attr = 0o644 << 16
            zf.writestr(info, src_path.read_bytes())
        built.append(out_path)
        print(f"Built {out_path.relative_to(LAB_ROOT)}")
    return built


if __name__ == "__main__":
    build_all()
