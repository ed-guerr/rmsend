"""Screen profiles. One generated page fills the screen, so text appears at
its real printed size on the device."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Device:
    name: str
    width_mm: float        # portrait screen width
    height_mm: float
    font_pt: float
    margin_x_mm: float
    margin_top_mm: float
    margin_bottom_mm: float  # keeps text clear of the device's "page x of y" label
    notes_margin_mm: float   # right margin with --notes-margin

    @property
    def aspect(self) -> float:
        return self.height_mm / self.width_mm

    @property
    def bottom_reserve(self) -> float:
        """Bottom margin as a fraction of the page width (for reflowed pages)."""
        return self.margin_bottom_mm / self.width_mm


DEVICES = {
    # Paper Pro Move: 7.3", 1696 x 954 px at 264 ppi.
    "move": Device("Paper Pro Move", 91.8, 163.2, 10, 5, 6, 13, 24),
    # Paper Pro: 11.8", 2160 x 1620 px at 229 ppi.
    "pro": Device("Paper Pro", 179.7, 239.6, 11, 12, 12, 16, 45),
}


def get(name: str) -> Device:
    try:
        return DEVICES[name]
    except KeyError:
        raise ValueError(f"unknown device {name!r}: use {' or '.join(DEVICES)}") from None
