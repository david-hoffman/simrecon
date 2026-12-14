"""Regenerate the frozen installed example with `python tests/demo_fixture.py`.

Use the locked environment. Only the accepted independent CE08 observer and
registration supply data. The archive contains no reconstruction or settings.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from ce08_finite_math import Array
from ce08_recovery_model import acquire, conventional, registration, transfer_table

ARCHIVE = Path(__file__).resolve().parents[1] / "src" / "simrecon" / "demo_data.npz"


def regenerate() -> dict[str, Array]:
    p = registration()
    transfer = transfer_table(p)
    data = acquire(p, transfer)
    raw = data["raw"]
    return {
        "raw": raw,
        "transfer": transfer,
        "truth": data["truth"],
        "average": conventional(raw),
    }


if __name__ == "__main__":
    np.savez_compressed(ARCHIVE, allow_pickle=False, **regenerate())
