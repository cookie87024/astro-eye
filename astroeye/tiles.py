"""Split a big image into overlapping tiles. Each object is reported by exactly one tile."""


def iter_tiles(shape, tile=1024, overlap=64):
    """Yield (y0, y1, x0, x1, core) where core=(cy0, cy1, cx0, cx1) is the
    non-overlapping part owned by this tile, in full-image coordinates."""
    ny, nx = shape
    for cy0 in range(0, ny, tile):
        cy1 = min(cy0 + tile, ny)
        for cx0 in range(0, nx, tile):
            cx1 = min(cx0 + tile, nx)
            y0, y1 = max(0, cy0 - overlap), min(ny, cy1 + overlap)
            x0, x1 = max(0, cx0 - overlap), min(nx, cx1 + overlap)
            yield y0, y1, x0, x1, (cy0, cy1, cx0, cx1)


def n_tiles(shape, tile=1024):
    return -(-shape[0] // tile) * -(-shape[1] // tile)
