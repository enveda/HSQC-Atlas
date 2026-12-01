"""Ragged numeric columns as a flat array plus offsets, and their parquet round-trip.

Peak lists, token sequences and fingerprint bits are all ragged. Keeping them as (flat, offsets)
makes slicing one row a view, which matters when a data loader does it millions of times.
"""

from dataclasses import dataclass

import numpy as np
import pyarrow as pa


@dataclass(frozen=True)
class Ragged:
    """Row ``i`` is ``flat[offsets[i]:offsets[i + 1]]``."""

    flat: np.ndarray
    offsets: np.ndarray

    def __len__(self) -> int:
        return len(self.offsets) - 1

    def row(self, i: int) -> np.ndarray:
        return self.flat[self.offsets[i] : self.offsets[i + 1]]

    def lengths(self) -> np.ndarray:
        return np.diff(self.offsets)

    def take(self, rows: np.ndarray) -> "Ragged":
        """A new Ragged holding only ``rows``, in that order."""
        return Ragged.from_rows([self.row(int(i)) for i in rows], dtype=self.flat.dtype)

    def concat(self, other: "Ragged") -> "Ragged":
        """The rows of ``self`` followed by the rows of ``other``."""
        return Ragged(
            flat=np.concatenate([self.flat, other.flat]),
            offsets=np.concatenate([self.offsets, other.offsets[1:] + self.offsets[-1]]),
        )

    @classmethod
    def from_rows(cls, rows: list[np.ndarray], *, dtype: np.dtype | type) -> "Ragged":
        lengths = np.fromiter((len(r) for r in rows), dtype=np.int64, count=len(rows))
        offsets = np.concatenate([[0], np.cumsum(lengths)]).astype(np.int64)
        flat = np.concatenate(rows).astype(dtype) if rows and offsets[-1] > 0 else np.zeros(0, dtype=dtype)
        return cls(flat=flat, offsets=offsets)

    def to_arrow(self) -> pa.Array:
        return pa.LargeListArray.from_arrays(pa.array(self.offsets, type=pa.int64()), pa.array(self.flat))

    @classmethod
    def from_arrow(cls, column: pa.ChunkedArray | pa.Array) -> "Ragged":
        array = column.combine_chunks() if isinstance(column, pa.ChunkedArray) else column
        offsets = array.offsets.to_numpy().astype(np.int64)
        # ``flatten`` honours the array's own offset, ``offsets`` does not, so rebase to zero.
        flat = array.flatten().to_numpy(zero_copy_only=False)
        return cls(flat=flat, offsets=offsets - offsets[0])
