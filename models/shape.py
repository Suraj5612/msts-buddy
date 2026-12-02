from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class TextureImage:
    """A decoded texture: `rgba` is a (height, width, 4) uint8 array."""
    width: int
    height: int
    rgba: np.ndarray
    has_alpha: bool = False


@dataclass
class ShapeMesh:
    """Flattened, ready-to-render mesh for one MSTS shape (highest-detail LOD).

    Every triangle owns its own three vertices (no index sharing) so that
    positions, UVs and the per-triangle texture slot can all be plain
    contiguous arrays:

      positions : (T, 3, 3) float32 — shape-space xyz per triangle corner,
                  already transformed through the matrix hierarchy
      uvs       : (T, 3, 2) float32
      tex_slot  : (T,) int32 — index into `texture_files`, -1 = untextured
      alpha_test: (T,) bool  — triangle's material asks for alpha cut-out
    """
    positions: np.ndarray
    uvs: np.ndarray
    tex_slot: np.ndarray
    alpha_test: np.ndarray
    texture_files: list[str] = field(default_factory=list)

    @property
    def triangle_count(self) -> int:
        return int(self.positions.shape[0])
