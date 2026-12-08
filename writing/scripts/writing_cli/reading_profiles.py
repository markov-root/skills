"""Optional, caller-supplied calibration and lexical norms for reading-map pilots."""

from __future__ import annotations

import csv
import hashlib
import io
import math
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ConcretenessNorms:
    """An explicitly admitted local ratings file, with declared access terms."""

    values: dict[str, float]
    provenance: dict

    @classmethod
    def load(cls, path: Path, *, source: str, terms: str, sha256: str):
        if not source or not terms:
            raise ValueError("norms require a source and declared access terms")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha256:
            raise ValueError("concreteness norms digest mismatch")
        tsv = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), delimiter="\t")
        if not {"word", "bigram", "conc_m"}.issubset(tsv.fieldnames or ()):
            raise ValueError("expected TSV columns word, bigram, conc_m")
        values = {}
        for row in tsv:
            if row["bigram"] != "0":
                continue
            value = float(row["conc_m"])
            token = row["word"].casefold()
            if token in values or not 1 <= value <= 5:
                raise ValueError(
                    "missing, duplicate or invalid single-word concreteness rating"
                )
            values[token] = value
        if not values:
            raise ValueError("no single-word concreteness ratings found")
        return cls(values, {"source": source, "terms": terms, "sha256": sha256})


@dataclass(frozen=True)
class AxisCalibration:
    reference_id: str
    sha256: str
    cutoffs: tuple[float, float, float, float]

    def __post_init__(self):
        if (
            not self.reference_id
            or len(self.sha256) != 64
            or any(c not in "0123456789abcdef" for c in self.sha256)
            or len(self.cutoffs) != 4
            or any(not math.isfinite(value) for value in self.cutoffs)
            or tuple(sorted(self.cutoffs)) != self.cutoffs
        ):
            raise ValueError(
                "calibration requires a frozen reference and four ordered cutoffs"
            )
