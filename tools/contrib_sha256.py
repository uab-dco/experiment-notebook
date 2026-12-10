#!/usr/bin/env python3
"""Write enb/config/contrib_sha256.csv, the SHA-256 of the archives in contrib/ (run it after changing them)."""
import hashlib
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV_PATH = os.path.join(ROOT, "enb", "config", "contrib_sha256.csv")


def contrib_csv():
    """The text that the CSV must have."""
    folder = os.path.join(ROOT, "contrib")
    lines = ["file,sha256"]
    for name in sorted(os.listdir(folder)):
        if name.endswith(("zip", ".gz")):
            with open(os.path.join(folder, name), "rb") as file:
                lines.append(f"{name},{hashlib.sha256(file.read()).hexdigest()}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    with open(CSV_PATH, "w", encoding="utf-8") as output:
        output.write(contrib_csv())
    print(f"Wrote {CSV_PATH}")
