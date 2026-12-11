"""Cohesion QA for a painted theme: renders a fixed set of scenes in the real game, measures how well everything on the
map blends together, and compares the result with an approved baseline, so a change is only kept when it is better.

  python3 qa.py render OUT_DIR          render the scenes (seeded game, four cities, a test set of improvements)
  python3 qa.py score OUT_DIR           measure them, write OUT_DIR/score.json and the contact sheets
  python3 qa.py compare BASE_DIR NEW_DIR  side-by-side sheets and the change in every score
  python3 qa.py judge OUT_DIR           an independent vision-model review against the cohesion rubric

Environment: QA_GAME (the built game folder, bin/Debug/net8.0), QA_DOTNET (dotnet root), DISPLAY.

The scores, each 0-100 with higher better:
  terrain_distinct   how reliably a tile's look tells its Civilization terrain (nearest-centroid accuracy over all
                     land tiles); a player must read the terrain at a glance
  grid_hidden        how little the tile grid shows: colour change across cell borders against change inside cells
  asset_blend        how well the pictures on the map (resources, huts, towns, improvements) sit in the land: their
                     colour strength and fine detail close to the ground's, no hard ring at their edge
  palette_unity      how close the colours of the pictures are to the palette of the land
  overall            the mean of the four
"""

import json
import os
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

CELL = 64
VIEW_W, VIEW_H = 15, 12
# the continent the scenes look at (seed 1234), in map cells
X0, Y0, X1, Y1 = 3, 3, 33, 39
NAMES = {0: 'desert', 1: 'plains', 2: 'grassland', 3: 'forest', 4: 'hills', 5: 'mountains', 6: 'tundra', 7: 'arctic',
         8: 'swamp', 9: 'jungle', 10: 'ocean', 11: 'river'}
# a test set of improvements across the continent's terrains: roads over hills, mountains and forest, a railroad,
# mines, fortresses and irrigation
IMPROVE = ([f'{x}_21_8' for x in range(10, 22)] + [f'{x}_24_8' for x in range(14, 20)] + [f'{x}_19_16' for x in range(12, 18)] +
           ['13_22_4', '18_17_4', '17_23_4', '21_18_32', '20_20_32'] +
           [f'{c}_2' for c in ('14_17', '15_17', '13_18', '14_18', '9_19', '9_20', '8_20', '7_21', '8_21')])
FONT = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'


def font(size):
    try:
        return ImageFont.truetype(FONT, size)
    except OSError:
        return ImageFont.load_default()


# ---------------------------------------------------------------- render

def render(out):
    os.makedirs(out, exist_ok=True)
    game = os.environ.get('QA_GAME')
    dotnet = os.environ.get('QA_DOTNET')
    if not game or not dotnet:
        sys.exit('set QA_GAME and QA_DOTNET')
    s = ['bootmap', 'w:3000', 'reveal', 'w:1500', 'coastal', 'w:2500'] + [f'improve:{c}' for c in IMPROVE]
    s.append(f'sites:{out}/sites.txt')
    shots = []
    for y in range(Y0, Y1, VIEW_H):
        for x in range(X0, X1, VIEW_W):
            s += [f'view:{x}_{y}', 'w:2800', f'shot:{out}/v_{x}_{y}.png']
            shots.append((x, y))
    s.append('quit')
    env = dict(os.environ, DOTNET_ROOT=dotnet, PATH=f'{dotnet}:{os.environ["PATH"]}', OPENCIVONE_SEED='1234', OPENCIVONE_NO_LABELS='1',
               LIVE_SCRIPT=','.join(s))
    log = open(f'{out}/game.log', 'w')
    subprocess.run(['timeout', '600', 'dotnet', 'OpenCivOne.dll'], cwd=game, env=env, stdout=log, stderr=log)
    world = Image.new('RGB', ((X1 - X0) * CELL, (Y1 - Y0) * CELL))
    for x, y in shots:
        tile = Image.open(f'{out}/v_{x}_{y}.png').crop((320, 32, 320 + VIEW_W * CELL, 32 + VIEW_H * CELL))
        world.paste(tile, ((x - X0) * CELL, (y - Y0) * CELL))
        os.remove(f'{out}/v_{x}_{y}.png')
    world.save(f'{out}/continent.png')
    world.resize((world.width // 2, world.height // 2), Image.LANCZOS).save(f'{out}/continent_50.png')
    print('rendered', out)


# ---------------------------------------------------------------- score

def load_sites(out):
    rows = [l.split() for l in open(f'{out}/sites.txt', encoding='utf-8-sig').read().strip().splitlines()]
    # the improvements' 0x80 bit is not an improvement
    return [[(lambda t: (t[0], t[1], t[2], t[3] & 0x7f))(tuple(int(v) for v in c.split(':'))) for c in r] for r in rows]


def lab(rgb):
    """CIE Lab of an RGB float array (0-255)."""
    c = rgb / 255.0
    c = np.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = c @ m.T / np.array([0.9505, 1.0, 1.089])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), (7.787 * xyz) + (16 / 116))
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def laplace(gray):
    return np.abs(4 * gray[1:-1, 1:-1] - gray[:-2, 1:-1] - gray[2:, 1:-1] - gray[1:-1, :-2] - gray[1:-1, 2:])


def cell_img(world, x, y, inset=0):
    a = np.asarray(world, np.float32)
    px, py = (x - X0) * CELL, (y - Y0) * CELL
    return a[py + inset:py + CELL - inset, px + inset:px + CELL - inset]


def features(rgb):
    L = lab(rgb)
    g = rgb @ np.array([0.299, 0.587, 0.114], np.float32)
    return np.concatenate([L.reshape(-1, 3).mean(0), L.reshape(-1, 3).std(0), [laplace(g).mean()]])


def score(out):
    world = Image.open(f'{out}/continent.png').convert('RGB')
    sites = load_sites(out)
    cells = [(x, y) for y in range(Y0, Y1) for x in range(X0, X1)]

    # terrain_distinct: nearest-centroid accuracy on clean land tiles (no resource, hut, city or improvement, and the
    # whole 3x3 around them the same terrain so a tile is judged on its own look)
    clean = {}
    for x, y in cells:
        t, sp, hut, imp = sites[y][x]
        if t == 10 or sp or hut or imp:
            continue
        if sum(sites[y + dy][x + dx][0] == t for dx in (-1, 0, 1) for dy in (-1, 0, 1)) >= 5:
            clean.setdefault(t, []).append(features(cell_img(world, x, y, 12)))
    clean = {t: np.array(v) for t, v in clean.items() if len(v) >= 2}
    allf = np.concatenate(list(clean.values()))
    mu, sd = allf.mean(0), allf.std(0) + 1e-6
    cent = {t: ((v - mu) / sd).mean(0) for t, v in clean.items()}
    right = total = 0
    confusion = {}
    for t, v in clean.items():
        for f in (v - mu) / sd:
            # leave-one-out would be stricter; with few samples per terrain the plain centroid is enough
            guess = min(cent, key=lambda c: np.linalg.norm(f - cent[c]))
            right += guess == t
            total += 1
            if guess != t:
                key = f'{NAMES[t]}->{NAMES[guess]}'
                confusion[key] = confusion.get(key, 0) + 1
    terrain_distinct = 100 * right / max(1, total)

    # grid_hidden: colour change across cell borders (where the terrain stays the same) against inside cells
    a = lab(np.asarray(world, np.float32))
    border, inner = [], []
    for x, y in cells:
        t = sites[y][x][0]
        if t == 10 or x + 1 >= X1 or sites[y][x + 1][0] != t:
            continue
        px, py = (x - X0 + 1) * CELL, (y - Y0) * CELL
        border.append(np.abs(a[py + 8:py + 56, px] - a[py + 8:py + 56, px - 1]).mean())
        inner.append(np.abs(a[py + 8:py + 56, px - 32] - a[py + 8:py + 56, px - 33]).mean())
    ratio = (np.mean(border) / max(1e-6, np.mean(inner))) if border else 1
    grid_hidden = float(np.clip(100 - (ratio - 1) * 100, 0, 100))

    # asset_blend and palette_unity: every cell with a picture against clean cells of its terrain
    by_t = {}
    for x, y in cells:
        t, sp, hut, imp = sites[y][x]
        if t != 10 and not (sp or hut or imp):
            by_t.setdefault(t, []).append(cell_img(world, x, y))
    ref = {}
    for t, v in by_t.items():
        arr = np.concatenate([c.reshape(-1, 3) for c in v])
        g = [laplace(c @ np.array([0.299, 0.587, 0.114], np.float32)).mean() for c in v]
        L = lab(arr)
        ref[t] = (np.percentile(np.hypot(L[:, 1], L[:, 2]), 90), np.mean(g), L.mean(0))
    land_lab = lab(np.concatenate([np.concatenate([c.reshape(-1, 3) for c in v]) for v in by_t.values()]))
    land_ab = land_lab[::7, 1:]
    kinds = {}
    for x, y in cells:
        t, sp, hut, imp = sites[y][x]
        kind = 'city' if imp & 1 else 'hut' if hut else 'resource' if sp else ('mine' if imp & 4 else 'fortress' if imp & 32 else
               'railroad' if imp & 16 else 'road' if imp & 8 else 'irrigation' if imp & 2 else None)
        if not kind or t not in ref or t == 10:
            continue
        c = cell_img(world, x, y)
        L = lab(c.reshape(-1, 3))
        chroma90 = np.percentile(np.hypot(L[:, 1], L[:, 2]), 90)
        g = c @ np.array([0.299, 0.587, 0.114], np.float32)
        detail = laplace(g).mean()
        rc, rd, _ = ref[t]
        sat_gap = abs(chroma90 - rc) / max(rc, 5)
        detail_gap = abs(np.log((detail + 1) / (rd + 1)))
        # a hard ring: luminance gradient in a ring round the cell centre against the cell's mean gradient
        gy, gx = np.gradient(g)
        mag = np.hypot(gx, gy)
        yy, xx = np.mgrid[0:CELL, 0:CELL]
        rr = np.hypot(xx - 32, yy - 32)
        ring = max(mag[(rr > rad - 1.5) & (rr < rad + 1.5)].mean() for rad in range(12, 28, 2)) / max(mag.mean(), 1e-6)
        blend = 100 * np.exp(-(1.2 * sat_gap + 1.0 * detail_gap + 0.35 * max(0, ring - 1.6)))
        # palette: how far the cell's colours are from the nearest land colours (a*b* nearest neighbour, sampled)
        ab = L[::9, 1:]
        d = np.sqrt(((ab[:, None, :] - land_ab[None, ::5, :]) ** 2).sum(-1)).min(1)
        unity = 100 * np.exp(-np.percentile(d, 90) / 18)
        kinds.setdefault(kind, []).append((blend, unity, sat_gap, detail_gap, ring, x, y))
    asset = {k: {'blend': float(np.mean([v[0] for v in vs])), 'palette': float(np.mean([v[1] for v in vs])),
                 'saturation_gap': float(np.mean([v[2] for v in vs])), 'detail_gap': float(np.mean([v[3] for v in vs])),
                 'edge_ring': float(np.mean([v[4] for v in vs])), 'count': len(vs),
                 'worst': [list(map(int, v[5:])) for v in sorted(vs)[:3]]} for k, vs in kinds.items()}
    asset_blend = float(np.mean([v['blend'] for v in asset.values()])) if asset else 0
    palette_unity = float(np.mean([v['palette'] for v in asset.values()])) if asset else 0
    result = {'terrain_distinct': round(terrain_distinct, 1), 'grid_hidden': round(grid_hidden, 1),
              'asset_blend': round(asset_blend, 1), 'palette_unity': round(palette_unity, 1),
              'overall': round(np.mean([terrain_distinct, grid_hidden, asset_blend, palette_unity]), 1),
              'terrain_confusion': confusion, 'assets': asset}
    json.dump(result, open(f'{out}/score.json', 'w'), indent=1)
    sheets(out, world, sites, result)
    return result


def sheets(out, world, sites, result):
    """Contact sheets for the human pass: every kind of picture at game size and 3x, and every terrain."""
    f = font(14)
    kinds = sorted(result['assets'].items())
    sheet = Image.new('RGB', (180 + 3 * (192 + 8), max(1, len(kinds)) * 200 + 10), (28, 28, 28))
    d = ImageDraw.Draw(sheet)
    for i, (k, v) in enumerate(kinds):
        d.text((8, i * 200 + 60), f'{k}\nblend {v["blend"]:.0f}\npalette {v["palette"]:.0f}\n(n={v["count"]})', fill='white', font=f)
        for j, (x, y) in enumerate(v['worst']):
            px, py = (x - X0) * CELL, (y - Y0) * CELL
            crop = world.crop((px - 32, py - 32, px + 96, py + 96)).resize((192, 192), Image.LANCZOS)
            sheet.paste(crop, (180 + j * 200, i * 200 + 5))
    sheet.save(f'{out}/assets_sheet.jpg', quality=90)


# ---------------------------------------------------------------- compare

def compare(base, new):
    b, n = json.load(open(f'{base}/score.json')), json.load(open(f'{new}/score.json'))
    lines = []
    for k in ('overall', 'terrain_distinct', 'grid_hidden', 'asset_blend', 'palette_unity'):
        delta = n[k] - b[k]
        lines.append(f'{k:17s} {b[k]:6.1f} -> {n[k]:6.1f}  ({delta:+.1f}){"  WORSE" if delta < -2 else ""}')
    for k in sorted(set(b['assets']) | set(n['assets'])):
        bv, nv = b['assets'].get(k, {}).get('blend'), n['assets'].get(k, {}).get('blend')
        if bv is not None and nv is not None:
            lines.append(f'  {k:15s} blend {bv:5.1f} -> {nv:5.1f} ({nv - bv:+.1f}){"  WORSE" if nv - bv < -3 else ""}')
    report = '\n'.join(lines)
    print(report)
    open(f'{new}/compare.txt', 'w').write(report)
    A, B = Image.open(f'{base}/continent_50.png'), Image.open(f'{new}/continent_50.png')
    s = Image.new('RGB', (A.width + B.width + 20, A.height + 40), (28, 28, 28))
    d = ImageDraw.Draw(s)
    s.paste(A, (0, 40)); s.paste(B, (A.width + 20, 40))
    d.text((8, 8), f'BASELINE  overall {b["overall"]}', fill='white', font=font(20))
    d.text((A.width + 28, 8), f'NEW  overall {n["overall"]}', fill='white', font=font(20))
    s.save(f'{new}/compare.jpg', quality=88)


# ---------------------------------------------------------------- judge

RUBRIC = """You are a senior art director reviewing a top-down 2D strategy-game map (a remake of Civilization 1) rendered
at game size. The target: a cohesive, AAA-quality painted map seen from straight above, where everything (terrain,
forests, mountains, rivers, coasts, towns, resources, roads, improvements) looks like it belongs to one painting:
the same light from the top left, the same soft shadows, the same level of detail, the same palette, nothing that
looks pasted on like a sticker or an icon. Each Civilization terrain must still be easy to tell apart.
Score each 1-10 and give one short sentence each: cohesion, stickers (10 = nothing looks pasted on), terrain_readability,
lighting_consistency, detail_consistency, overall. Then list the three most damaging problems, most damaging first,
each with what to change. Answer as JSON with keys scores (object), problems (list of strings)."""


def judge(out):
    import base64
    import urllib.request
    img = Image.open(f'{out}/continent.png')
    crops = [img.crop((0, 0, 960, 768)), img.crop((640, 640, 1600, 1408)), img]
    content = [{'type': 'text', 'text': RUBRIC}]
    for c in crops:
        c = c.copy()
        c.thumbnail((1400, 1400))
        p = f'{out}/_judge.jpg'
        c.save(p, quality=90)
        content.append({'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,' + base64.b64encode(open(p, 'rb').read()).decode()}})
    body = json.dumps({'model': os.environ.get('QA_JUDGE_MODEL', 'gpt-4o'), 'response_format': {'type': 'json_object'},
                       'messages': [{'role': 'user', 'content': content}]}).encode()
    req = urllib.request.Request('https://api.openai.com/v1/chat/completions', body,
                                 {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + os.environ.get('OPENAI_API_KEY', 'sk-dummy')})
    r = json.load(urllib.request.urlopen(req, timeout=300))
    verdict = json.loads(r['choices'][0]['message']['content'])
    json.dump(verdict, open(f'{out}/judge.json', 'w'), indent=1)
    print(json.dumps(verdict, indent=1))
    return verdict


if __name__ == '__main__':
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    cmd = sys.argv[1]
    if cmd == 'render':
        render(sys.argv[2])
    elif cmd == 'score':
        print(json.dumps({k: v for k, v in score(sys.argv[2]).items() if k != 'assets'}, indent=1))
    elif cmd == 'compare':
        compare(sys.argv[2], sys.argv[3])
    elif cmd == 'judge':
        judge(sys.argv[2])
    else:
        sys.exit(__doc__)
