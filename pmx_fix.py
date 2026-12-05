"""Pindahkan weight tulang dada (nama mengandung kata kunci) ke tulang induk non-dada, langsung di file PMX.
Aman: kalau parsing gagal, model asli dipakai apa adanya."""
import pathlib, struct, zipfile


class R:
    def __init__(s, b): s.b, s.p = b, 0
    def u(s, f):
        v = struct.unpack_from('<' + f, s.b, s.p); s.p += struct.calcsize('<' + f); return v
    def skip(s, n): s.p += n
    def text(s, enc):
        n, = s.u('i'); t = s.b[s.p:s.p + n].decode(enc, 'replace'); s.p += n; return t


def idx(r, size, signed=True):
    return r.u({1: 'b', 2: 'h', 4: 'i'}[size] if signed else {1: 'B', 2: 'H', 4: 'i'}[size])[0]


def patch_pmx(data, keyword):
    """return (data_baru, jumlah_vertex_berubah, daftar_tulang_dada) atau (data, 0, [])"""
    r = R(data)
    if data[:4] != b'PMX ': raise ValueError('bukan PMX')
    r.skip(4); ver, = r.u('f'); n, = r.u('B'); g = r.u('B' * n)
    enc = 'utf-16-le' if g[0] == 0 else 'utf-8'
    uvn, vs, ts, ms, bs = g[1], g[2], g[3], g[4], g[5]
    for _ in range(4): r.text(enc)
    nv, = r.u('i'); slots = []  # (offset, bone_index)
    for _ in range(nv):
        r.skip(12 + 12 + 8 + 16 * uvn)
        t, = r.u('B')
        k = {0: 1, 1: 2, 2: 4, 3: 2, 4: 4}[t]
        for _ in range(k):
            slots.append((r.p, bs)); idx(r, bs)
        r.skip({0: 0, 1: 4, 2: 16, 3: 4 + 36, 4: 16}[t])
        r.skip(4)
    nf, = r.u('i'); r.skip(nf * vs)
    nt, = r.u('i')
    for _ in range(nt): r.text(enc)
    nm, = r.u('i')
    for _ in range(nm):
        r.text(enc); r.text(enc); r.skip(16 + 12 + 4 + 12 + 1 + 16 + 4)
        idx(r, ts); idx(r, ts); r.skip(1)
        sf, = r.u('B')
        idx(r, ts) if sf == 0 else r.skip(1)
        r.text(enc); r.skip(4)
    nb, = r.u('i'); names, parent = [], []
    for _ in range(nb):
        names.append(r.text(enc)); r.text(enc); r.skip(12)
        parent.append(idx(r, bs)); r.skip(4)
        fl, = r.u('H')
        idx(r, bs) if fl & 1 else r.skip(12)
        if fl & 0x300: idx(r, bs); r.skip(4)
        if fl & 0x400: r.skip(12)
        if fl & 0x800: r.skip(24)
        if fl & 0x2000: r.skip(4)
        if fl & 0x20:
            idx(r, bs); r.skip(8)
            lc, = r.u('i')
            for _ in range(lc):
                idx(r, bs); lim, = r.u('B')
                if lim: r.skip(24)
    kw = keyword.lower()
    chest = {i for i, nm_ in enumerate(names) if kw in nm_.lower()}
    if not chest: return data, 0, []
    def target(i):
        while i in chest and parent[i] >= 0: i = parent[i]
        return i
    out = bytearray(data); changed = set()
    fmt = {1: 'b', 2: 'h', 4: 'i'}[bs]
    for vi, (off, _) in enumerate(slots):
        b, = struct.unpack_from('<' + fmt, out, off)
        if b in chest:
            struct.pack_into('<' + fmt, out, off, target(b)); changed.add(off)
    return bytes(out), len(changed), sorted(names[i] for i in chest)


def fix_model(path, keyword, outdir):
    """path: .pmx atau .zip berisi pmx. Kembalikan path baru (atau path lama bila tidak ada perubahan)."""
    if not keyword: return path
    path = pathlib.Path(path); outdir = pathlib.Path(outdir)
    try:
        if path.suffix.lower() == '.pmx':
            nd, c, ch = patch_pmx(path.read_bytes(), keyword)
            print(f'[pmx_fix] {path.name}: {c} slot weight dipindah dari {ch}', flush=True)
            if not c: return path
            dst = outdir / ('fixed_' + path.name); dst.write_bytes(nd); return dst
        if path.suffix.lower() == '.zip':
            dst = outdir / 'model_fixed.zip'; total = 0
            with zipfile.ZipFile(path) as zi, zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zo:
                for info in zi.infolist():
                    name = info.filename
                    if not info.flag_bits & 0x800 and not name.isascii():  # nama non-UTF8: pulihkan
                        try: raw = name.encode('cp437')
                        except UnicodeEncodeError: raw = None  # sudah teks: pakai apa adanya
                        if raw is not None:
                            for e in ('utf-8', 'cp932', 'gbk'):
                                try: name = raw.decode(e); break
                                except UnicodeDecodeError: pass
                    data = zi.read(info)
                    if name.lower().endswith('.pmx'):
                        data, c, ch = patch_pmx(data, keyword); total += c
                        print(f'[pmx_fix] {name}: {c} slot weight dipindah dari {ch}', flush=True)
                    zo.writestr(zipfile.ZipInfo(name, info.date_time), data, zipfile.ZIP_DEFLATED)
            if not total: dst.unlink(); return path
            return dst
    except Exception as e:
        print('[pmx_fix] DILEWATI, model asli dipakai:', repr(e), flush=True)
    return path
