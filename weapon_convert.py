"""Konversi pedang PMX -> longsword MHGU (MOD 212) memakai ARC asli sebagai template.

Yang diganti: geometri mesh stride-20 bertulang 0 (bilah+gagang), warna (_BM) dan mask (_BM+A).
Mesh lain, termasuk sarung, dikempiskan (tidak terlihat). Tulang, material, dan nama resource tetap.
Butuh Python 3.13 (modul pmxparse/texwrite diambil dari exe Appearance Studio).
"""
import argparse, contextlib, importlib.abc, importlib.util, io, struct, sys, zipfile, zlib
from pathlib import Path
import numpy as np
from PIL import Image

STRIDE, ATLAS_TILE = 20, 512


def load_app(exe):
    from PyInstaller.archive.readers import CArchiveReader
    a = CArchiveReader(str(exe))
    z = a.open_embedded_archive(next(n for n in a.toc if n.lower().endswith('.pyz')))

    class Finder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
        def find_spec(self, name, path=None, target=None):
            if name in ('pmxparse', 'texwrite'):
                return importlib.util.spec_from_loader(name, self)

        def create_module(self, spec):
            return None

        def exec_module(self, mod):
            mod.__file__ = str(exe)
            exec(z.extract(mod.__name__), mod.__dict__)

    sys.meta_path.insert(0, Finder())


# ---------- ARC ----------
def read_arc(data):
    assert data[:4] == b'ARC\0', 'bukan file ARC'
    out = []
    for i in range(struct.unpack_from('<H', data, 6)[0]):
        o = 12 + i * 80
        _, csize, dsize, off = struct.unpack_from('<4I', data, o + 64)
        raw = zlib.decompress(data[off:off + csize])
        assert len(raw) == dsize & 0x1fffffff
        out.append({'name': data[o:o + 64].split(b'\0')[0].decode(), 'at': o, 'off': off, 'flags': dsize & 0xe0000000, 'raw': raw})
    return out


def write_arc(template, entries):
    start = min(e['off'] for e in entries)
    out = bytearray(template[:start])
    for e in sorted(entries, key=lambda e: e['off']):
        comp = zlib.compress(e['raw'], 9)
        struct.pack_into('<3I', out, e['at'] + 68, len(comp), len(e['raw']) | e['flags'], len(out))
        out += comp
    return bytes(out)


# ---------- MOD ----------
def quant_matrix(mod):
    nb = struct.unpack_from('<H', mod, 6)[0]
    bo = struct.unpack_from('<I', mod, 36)[0]
    mat = lambda o: np.array(struct.unpack_from('<16f', mod, o)).reshape(4, 4).T
    return mat(bo + nb * 24) @ mat(bo + nb * 88)


def read_meshes(mod):
    nm = struct.unpack_from('<H', mod, 8)[0]
    _, _, _, mo, vo, fo = struct.unpack_from('<6I', mod, 36)
    Q = quant_matrix(mod)
    out = []
    for k in range(nm):
        head = bytearray(mod[mo + 48 * k:mo + 48 * k + 48])
        count, stride = struct.unpack_from('<H', head, 2)[0], head[10]
        start, rel, _, first, total = struct.unpack_from('<5I', head, 12)
        base = vo + rel + start * stride
        verts = [bytes(mod[base + j * stride:base + (j + 1) * stride]) for j in range(count)]
        idx = [i if i == 0xffff else i - start for i in struct.unpack_from(f'<{total}H', mod, fo + first * 2)]
        assert all(i == 0xffff or 0 <= i < count for i in idx), 'indeks di luar batas'
        pos = np.array([struct.unpack_from('<3h', v) for v in verts]) / 32767
        out.append({'head': head, 'stride': stride, 'verts': verts, 'idx': idx,
                    'pos': pos @ Q[:3, :3].T + Q[:3, 3],
                    'bones': {struct.unpack_from('<h', v, 6)[0] for v in verts},
                    'mat': struct.unpack_from('<I', head, 4)[0] >> 12 & 0xfff})
    return out


def triangles(idx):
    strip, out = [], []
    for i in idx:
        if i == 0xffff:
            strip = []
            continue
        strip.append(i)
        if len(strip) >= 3:
            a, b, c = strip[-3:]
            if len(strip) % 2 == 0:
                a, b = b, a
            if len({a, b, c}) == 3:
                out.append((a, b, c))
    return out


def write_mod(template, meshes):
    _, _, _, mo, vo, _ = struct.unpack_from('<6I', template, 36)
    out = bytearray(template[:vo])
    vbuf, ibuf, nverts, ntris = bytearray(), [], 0, 0
    for k, m in enumerate(meshes):
        head, n = m['head'], len(m['verts'])
        assert 0 < n < 0xffff, 'jumlah vertex per mesh melebihi batas 65534'
        struct.pack_into('<H', head, 2, n)
        struct.pack_into('<2I', head, 12, 0, len(vbuf))
        struct.pack_into('<2I', head, 24, len(ibuf), len(m['idx']))
        struct.pack_into('<2H', head, 40, 0, n - 1)
        out[mo + 48 * k:mo + 48 * k + 48] = head
        vbuf += b''.join(m['verts'])
        ibuf += m['idx'] + [0xffff]
        nverts += n
        ntris += len(triangles(m['idx']))
    fo = vo + len(vbuf)
    struct.pack_into('<4I', out, 12, nverts, len(ibuf), ntris, len(vbuf))
    struct.pack_into('<I', out, 56, fo)
    out += vbuf + struct.pack(f'<{len(ibuf)}H', *ibuf)
    # offset @60 = bagian penutup (u32 0), tepat di fo + (jumlah indeks + 1) * 2 (tanpa perataan)
    out += bytes(2)
    struct.pack_into('<I', out, 60, len(out))
    out += bytes(4)
    return bytes(out)


# ---------- PMX ----------
def zip_name(info):
    n = info.filename
    if not info.flag_bits & 0x800:
        for enc in ('utf-8', 'gbk'):
            try:
                return n.encode('cp437').decode(enc)
            except UnicodeError:
                pass
    return n


def load_source(zpath, want, work):
    import pmxparse
    with zipfile.ZipFile(zpath) as z:
        files = {zip_name(i).replace('\\', '/'): i for i in z.infolist() if not i.is_dir()}
        pmx = [n for n in files if n.lower().endswith('.pmx')]
        hit = [n for n in pmx if want.lower() in n.lower()]
        if len(hit) != 1:
            raise SystemExit(f'--pmx {want!r} harus cocok tepat satu file. Isi zip: {pmx}')
        path = work / 'weapon.pmx'
        path.write_bytes(z.read(files[hit[0]]))
        with contextlib.redirect_stdout(io.StringIO()):
            p = pmxparse.parse_pmx(str(path))
        folder = hit[0].rpartition('/')[0]
        lower = {n.lower(): n for n in files}
        images = []
        for t in p['textures']:
            key = '/'.join(x for x in (folder, t.replace('\\', '/')) if x).lower()
            images.append(Image.open(io.BytesIO(z.read(files[lower[key]]))).convert('RGB') if key in lower else None)
    print('model senjata:', hit[0])
    return p, images


def build_geometry(p, images, a):
    P = np.array(p['verts']['pos'], float)
    N = np.array(p['verts']['normal'], float)
    UV = np.array(p['verts']['uv'], float)
    F = np.array(p['faces']).reshape(-1, 3)
    mats = np.repeat(np.arange(len(p['materials'])), [m['surface_count'] // 3 for m in p['materials']])
    assert len(mats) == len(F), 'pembagian material tidak cocok dengan jumlah segitiga'

    # sumbu: panjang, lebar, tebal (dari ukuran bounding box)
    L, W, T = np.argsort(np.ptp(P, axis=0))[::-1]
    sign = 1 if a.handle_at == '+' else -1
    along = (P[:, L] * sign).max() - P[:, L] * sign          # 0 = ujung gagang
    length = along.max()
    knots_in = np.array([0, a.pommel_frac, a.guard_frac, 1]) * length
    blade = (a.tip_z - a.guard_z) / (length - knots_in[2])
    knots_out = [a.pommel_z, a.pommel_z + knots_in[1] * blade, a.guard_z, a.tip_z]
    assert np.all(np.diff(knots_out) > 0), 'guard_frac/pommel_frac tidak masuk akal untuk model ini'
    Z = np.interp(along, knots_in, knots_out)
    slopes = np.diff(knots_out) / np.diff(knots_in)
    sz = slopes[np.clip(np.searchsorted(knots_in, along, side='right') - 1, 0, 2)]

    shaft = (along > knots_in[1]) & (along < knots_in[2])
    assert shaft.any(), 'tidak ada vertex di area gagang'
    center = np.median(P[shaft], axis=0)
    sx, sy = blade * a.width, blade * a.thickness
    # pemetaan dengan determinan -1 (PMX kidal -> GU); roll 180 membalik sisi tajam
    flip = -1 if a.roll == 180 else 1
    ex = np.zeros(3); ex[W] = 1
    ey = np.zeros(3); ey[T] = 1
    ez = np.zeros(3); ez[L] = -sign
    if np.linalg.det(np.array([ex, ey, ez])) > 0:
        ey = -ey
    ex, ey = ex * flip, ey * flip
    G = np.stack([(P - center) @ ex * sx + a.grip_x, (P - center) @ ey * sy + a.grip_y, Z], 1)
    GN = np.stack([N @ ex / sx, N @ ey / sy, N @ ez / sz], 1)
    GN /= np.maximum(np.linalg.norm(GN, axis=1, keepdims=True), 1e-9)

    # arah segitiga harus searah normal (konvensi file asli)
    face = np.cross(G[F[:, 1]] - G[F[:, 0]], G[F[:, 2]] - G[F[:, 0]])
    if (np.sum(face * GN[F].sum(1), 1) > 0).mean() < 0.5:
        F = F[:, [0, 2, 1]]

    # atlas: satu kolom per tekstur
    used = sorted({p['materials'][m]['tex_index'] for m in mats})
    assert all(0 <= t < len(images) and images[t] for t in used), 'ada material tanpa tekstur'
    cols = 1 << (len(used) - 1).bit_length()
    atlas = Image.new('RGB', (ATLAS_TILE * cols, ATLAS_TILE * (1 if cols < 2 else cols // 2 * 2)))
    for c, t in enumerate(used):
        atlas.paste(images[t].resize((ATLAS_TILE, atlas.height), Image.Resampling.LANCZOS), (c * ATLAS_TILE, 0))
    assert UV.min() > -0.001 and UV.max() < 1.001, 'UV berulang (di luar 0..1) belum didukung'
    # pecah vertex per tekstur
    remap, verts, tris = {}, [], []
    for tri, m in zip(F, mats):
        c = used.index(p['materials'][m]['tex_index'])
        out = []
        for v in tri:
            key = (int(v), c)
            if key not in remap:
                remap[key] = len(verts)
                u, t = np.clip(UV[v], 0, 1)
                verts.append((G[v], GN[v], ((c + u) / cols, t)))
            out.append(remap[key])
        tris.append(out)
    return verts, tris, atlas


def simplify(verts, tris, max_tris):
    """Pengurangan poligon sederhana: gabungkan vertex per sel (posisi + UV) sampai di bawah batas."""
    if not max_tris or len(tris) <= max_tris:
        return verts, tris
    for cell in np.geomspace(0.2, 12, 60):
        first, to = {}, []
        for i, (pos, _, uv) in enumerate(verts):
            key = (*np.floor(pos / (cell, cell, cell * 2)).astype(int), *np.floor(np.array(uv) * 24).astype(int))
            to.append(first.setdefault(key, i))
        new, seen = [], set()
        for t in tris:
            n = [to[v] for v in t]
            if len(set(n)) == 3 and frozenset(n) not in seen:
                seen.add(frozenset(n)); new.append(n)
        if len(new) <= max_tris:
            break
    used = sorted({v for t in new for v in t})
    at = {v: i for i, v in enumerate(used)}
    return [verts[v] for v in used], [[at[v] for v in t] for t in new]


def pack_vertices(verts, Q, color):
    Qi = np.linalg.inv(Q)
    out = []
    for pos, n, uv in verts:
        q = Qi[:3, :3] @ pos + Qi[:3, 3]
        if q.min() < -1.0001 or q.max() > 1.0001:
            raise SystemExit(f'posisi {pos.round(1)} di luar jangkauan model template; kecilkan width/thickness/panjang')
        out.append(struct.pack('<3hh3bB', *np.rint(np.clip(q, -1, 1) * 32767).astype(int), 0,
                               *np.rint(n * 127).astype(int), 127) + color + struct.pack('<2e', *uv))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--app', required=True, help='MHGUAppearanceStudio.exe')
    ap.add_argument('--zip', required=True)
    ap.add_argument('--pmx', default='大剑', help='potongan nama file PMX senjata')
    ap.add_argument('--template', required=True, help='ARC longsword asli, mis. 175.arc')
    ap.add_argument('--out', default='out')
    ap.add_argument('--handle-at', default='+', choices=['+', '-'], help='ujung gagang pada sumbu panjang')
    ap.add_argument('--guard-frac', type=float, default=0.224, help='batas gagang/bilah, diukur dari ujung gagang')
    ap.add_argument('--pommel-frac', type=float, default=0.088, help='panjang hiasan pangkal (tidak diregang)')
    ap.add_argument('--pommel-z', type=float, default=-97)
    ap.add_argument('--guard-z', type=float, default=24)
    ap.add_argument('--tip-z', type=float, default=179)
    ap.add_argument('--width', type=float, default=1.8)
    ap.add_argument('--thickness', type=float, default=1.5)
    ap.add_argument('--roll', type=int, default=0, choices=[0, 180])
    ap.add_argument('--grip-x', type=float, default=-2)
    ap.add_argument('--grip-y', type=float, default=1.5)
    ap.add_argument('--max-tris', type=int, default=0, help='0 = tanpa pengurangan poligon')
    ap.add_argument('--tex-size', type=int, default=1024, choices=[256, 512, 1024], help='sisi tekstur atlas')
    a = ap.parse_args()

    load_app(Path(a.app).resolve())
    import texwrite
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    template = Path(a.template).read_bytes()
    entries = read_arc(template)
    mods = [e for e in entries if e['raw'][:4] == b'MOD\0']
    assert len(mods) == 1 and mods[0]['raw'][4] == 212, 'template harus berisi satu MOD 212'
    mod = mods[0]['raw']
    meshes = read_meshes(mod)
    targets = [m for m in meshes if m['stride'] == STRIDE and m['bones'] == {0}]
    if not targets:
        raise SystemExit('template tidak punya mesh stride-20 bertulang 0; ID senjata ini belum didukung')

    p, images = load_source(a.zip, a.pmx, out)
    (out / 'weapon.pmx').unlink()
    verts, tris, atlas = build_geometry(p, images, a)
    verts, tris = simplify(verts, tris, a.max_tris)
    atlas = atlas.resize((atlas.width * a.tex_size // 1024, atlas.height * a.tex_size // 1024), Image.Resampling.LANCZOS)
    packed = pack_vertices(verts, quant_matrix(mod), targets[0]['verts'][0][12:16])
    strip = [i for t in tris for i in (*t, 0xffff)][:-1]
    for m in meshes:
        if any(m is t for t in targets):
            m['verts'], m['idx'] = packed, list(strip)
        else:                       # kempiskan: semua vertex ke satu titik
            m['verts'] = [m['verts'][0][:6] + v[6:] for v in m['verts']]
    mods[0]['raw'] = write_mod(mod, meshes)
    print(f'mesh diganti: {len(targets)}, vertex {len(packed)}, segitiga {len(tris)} per mesh')

    seen = set()
    for e in entries:
        leaf = e['name'].split('\\')[-1]
        if e['raw'][:4] != b'TEX\0' or 'common' in e['name']:
            continue
        if leaf.endswith('_BM'):
            img = atlas.convert('RGBA'); img.putalpha(0); fmt = 'DXT5'
        elif leaf.endswith('_BM+A'):
            img = Image.new('RGBA', atlas.size, (40, 40, 40, 255)); fmt = 'ATI1'
        else:
            continue
        old = texwrite.parse_tex(e['raw'])
        e['raw'] = texwrite.encode_tex(img, fmt, mip_count=int(np.log2(min(img.size))) + 1, unk1=old.unk1,
                                       unused=old.unused, alpha_flags=old.alpha_flags, unk2=old.unk2, unk3=old.unk3,
                                       channel_packed_alpha=True)
        seen.add(leaf.rsplit('_', 1)[1]); texwrite.parse_tex(e['raw'])
    assert seen == {'BM', 'BM+A'}, f'tekstur template tidak lengkap: {seen}'

    parts = Path(a.template).resolve().parts
    rel = Path('nativeNX/arc/weapon') / parts[-2] / parts[-1]
    dst = out / rel; dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(write_arc(template, entries))

    # baca balik
    back = read_arc(dst.read_bytes())
    newmod = next(e['raw'] for e in back if e['raw'][:4] == b'MOD\0')
    ic, fo, end = struct.unpack_from('<I', newmod, 16)[0], *struct.unpack_from('<2I', newmod, 56)
    assert end == fo + (ic + 1) * 2 and newmod[end:] == bytes(4), 'offset penutup MOD salah'
    check = read_meshes(newmod)
    for m, c in zip(meshes, check):
        assert m['verts'] == c['verts'] and m['idx'] == c['idx'], 'baca balik tidak cocok'
    atlas.save(out / 'atlas.png')
    print('OK:', dst, dst.stat().st_size, 'byte (baca balik cocok)')


if __name__ == '__main__':
    main()
