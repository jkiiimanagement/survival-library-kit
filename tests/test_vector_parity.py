"""The build machine's vector index and the box's must rank identically, near-ties included."""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "box" / "library"))
sys.path.insert(0, str(ROOT / "pipeline"))
import vector_index as vi  # noqa: E402
import vectors as bv  # noqa: E402


def test_build_side_and_box_side_return_the_same_ranking(tmp_path):
    rng = np.random.default_rng(7)
    base = rng.standard_normal((4000, bv.DIM)).astype(np.float32)
    base[1000:1400] = base[0] + rng.standard_normal((400, bv.DIM)).astype(np.float32) * 1e-3      # a block of near-duplicates: near-tied scores
    base /= np.linalg.norm(base, axis=1, keepdims=True)
    half = base.astype(np.float16)
    np.save(tmp_path / "vec-0.f16.npy", half[:2500])
    np.save(tmp_path / "vec-1.f16.npy", half[2500:])
    assert bv.pack(str(tmp_path), str(tmp_path / "vectors.f16")) == 4000
    build, box = vi.NumpyVectorIndex(str(tmp_path)), bv.FlatVectorIndex(str(tmp_path / "vectors.f16"), block=512)
    for seed in range(5):
        q = base[seed * 300] + np.random.default_rng(seed).standard_normal(bv.DIM).astype(np.float32) * 0.05
        assert build.search(q, None, 50) == box.search(q, None, 50)
        allowed = list(range(900, 1500))
        assert build.search(q, allowed, 50) == box.search(q, allowed, 50)


def test_rows_held_in_memory_rank_the_same_as_rows_read_from_the_file(tmp_path):
    rng = np.random.default_rng(3)
    base = rng.standard_normal((3000, bv.DIM)).astype(np.float32)
    base /= np.linalg.norm(base, axis=1, keepdims=True)
    base.astype(np.float16).tofile(tmp_path / "vectors.f16")
    cold, warm = bv.FlatVectorIndex(str(tmp_path / "vectors.f16"), block=256), bv.FlatVectorIndex(str(tmp_path / "vectors.f16"), block=256)
    assert warm.keep_in_memory(np.arange(500, 2000)) == 1500
    q = base[700] + 0.05
    inside, straddling = np.arange(600, 1900), np.arange(100, 900)
    assert warm.search(q, inside, 30) == cold.search(q, inside, 30)               # all held: answered from memory
    assert warm.search(q, straddling, 30) == cold.search(q, straddling, 30)       # some not held: read from the file
    assert warm.search(q, None, 30) == cold.search(q, None, 30) and warm.search(q, list(range(600, 700)), 5) == cold.search(q, list(range(600, 700)), 5)
