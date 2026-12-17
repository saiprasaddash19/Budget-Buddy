"""Version 1 batch mode: read every receipt photo and PDF in a folder and write a CSV.

Usage (from the backend/ folder):
    python -m scripts.extract_folder path/to/receipts receipts.csv
"""

import csv
import mimetypes
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from app import gemini  # noqa: E402
from app.extract import ExtractionError, extract_receipt  # noqa: E402

FILE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".pdf"}
FIELDS = ["file", "date", "vendor", "total", "tax", "currency", "category", "payment", "confidence", "status"]


def main(folder: str, out: str = "receipts.csv") -> None:
    files = sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in FILE_EXT)
    if not files:
        print(f"No photos or PDFs found in {folder}")
        return
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        for i, p in enumerate(files, 1):
            print(f"[{i}/{len(files)}] {p.name}")
            media = mimetypes.guess_type(p.name)[0] or "image/jpeg"
            try:
                d = extract_receipt(p.read_bytes(), media)
                check = d["confidence"] < 0.7 or d["unsure"] or not d["date"] or not d["vendor"] or d["total"] is None
                w.writerow({"file": p.name, **d, "status": "Needs review" if check else "OK"})
            except Exception as e:  # one bad file must not stop the rest
                why = e if isinstance(e, ExtractionError) else (gemini.problem(e) or (0, repr(e)))[1]
                w.writerow({"file": p.name, "status": f"Failed: {why}"})
    print(f"Wrote {out}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(*sys.argv[1:3])
