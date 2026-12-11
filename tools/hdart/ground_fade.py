"""Fades the patch of ground a top-down picture was painted on, so only its subject (huts, animals, a pool, crops)
stays solid and the patch melts into the land the game paints under it.

The ground's colour is taken from the picture's rim; pixels near that colour fade out, more so towards the rim.

Usage: python3 ground_fade.py SRC.png OUT.png [--keep 0.25]
"""
import sys

import numpy as np
from PIL import Image
from scipy import ndimage


def fade(img, keep=0.25):
    a = np.asarray(img.convert('RGBA'), np.float32)
    rgb, alpha = a[..., :3], a[..., 3]
    solid = alpha > 128
    dist = ndimage.distance_transform_edt(solid)
    rim = solid & (dist < 10)
    ground = np.median(rgb[rim], 0)
    diff = np.sqrt(((rgb - ground) ** 2).sum(-1))
    subject = np.clip((diff - 28) / 40, 0, 1)
    subject = ndimage.grey_dilation(subject, size=(3, 3))
    toward_rim = np.clip(dist / (0.35 * dist.max()), 0, 1)
    ground_alpha = keep * toward_rim
    a[..., 3] = alpha * np.maximum(subject, ground_alpha)
    return Image.fromarray(a.clip(0, 255).astype(np.uint8), 'RGBA')


if __name__ == '__main__':
    args = sys.argv[1:]
    keep = 0.25
    if '--keep' in args:
        i = args.index('--keep'); keep = float(args[i + 1]); del args[i:i + 2]
    fade(Image.open(args[0]), keep).save(args[1])
