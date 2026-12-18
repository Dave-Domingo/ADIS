"""Run 1b sampling index: adds vehicle locations and hard-negative locations to the v1 index.

Hard negatives = training images with NO Road-Blocked pixels. For those that contain heavily damaged
buildings (Building_Major_Damage / Building_Total_Destruction, i.e. debris fields), we store those pixel
locations so crops can be centered on the debris that the run-1 model mistakes for blocked road.

Writes data/rescuenet_train/sampling_index_v2.npz (v1 index left untouched, read-only).
Usage: python build_sampling_index_v2.py <data_root>
"""

import os
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_sampling_index import GRID, read_mask  # noqa: E402

VEHICLE, BLDG_MAJOR, BLDG_DESTROYED = 6, 4, 5


def main():
    tr = os.path.join(sys.argv[1], "rescuenet_train")
    v1 = dict(np.load(os.path.join(tr, "sampling_index.npz")))
    names = v1["ids"]

    def one(i):
        m = read_mask(os.path.join(tr, "labels", f"{i}_lab.png"))[::GRID, ::GRID]
        veh = np.argwhere(m == VEHICLE).astype(np.int32) * GRID
        dmg = np.argwhere((m == BLDG_MAJOR) | (m == BLDG_DESTROYED)).astype(np.int32) * GRID
        return veh, dmg

    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(one, names))
    has_rb = np.diff(v1["rb_offsets"]) > 0
    veh_off = np.cumsum([0] + [len(r[0]) for r in res])
    # damage points only kept for hard-negative images (no Road-Blocked)
    dmg_lists = [r[1] if not has_rb[k] else np.zeros((0, 2), np.int32) for k, r in enumerate(res)]
    dmg_off = np.cumsum([0] + [len(d) for d in dmg_lists])
    out = os.path.join(tr, "sampling_index_v2.npz")
    np.savez_compressed(out, **v1,
                        veh_yx=np.concatenate([r[0] for r in res]), veh_offsets=veh_off,
                        hn_imgs=np.flatnonzero(~has_rb),
                        dmg_yx=np.concatenate(dmg_lists), dmg_offsets=dmg_off)
    n_veh = int((np.diff(veh_off) > 0).sum()); n_hn = int((~has_rb).sum()); n_dmg = int((np.diff(dmg_off) > 0).sum())
    print(f"v2 index: {len(names)} images | with vehicles {n_veh} | hard-negative (no Road-Blocked) {n_hn} "
          f"| of which with heavy building damage {n_dmg} | {os.path.getsize(out) / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
