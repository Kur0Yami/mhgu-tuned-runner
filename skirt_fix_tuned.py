"""Pindahkan weight tulang rok (DressA/DressB/DressBelt) dan lengan baju (Sleeve) di PMX ke tulang tubuh.

Alasan: tulang-tulang itu ratusan helai tunggal yang menempel ke 上半身 dan disimulasikan fisika; kapasitas
fisika game hanya 235 node, jadi hasilnya sobek / terlempar. Setelah weight dipindah, mesh rok & lengan baju
ikut kaki / lengan secara statis (stabil) dan fisika tulang-tulang itu tidak diperlukan lagi.

Hanya mengubah blok vertex PMX (format 2.0 / 2.1). Bagian lain file disalin apa adanya.
"""
import math, os, pathlib, re, struct

SKIRT_RE = re.compile(os.environ.get('SKIRT_BONE_REGEX') or r'^(DressA|DressB|DressBelt|Skirt)')
SLEEVE_RE = re.compile(os.environ.get('SLEEVE_BONE_REGEX') or r'Sleeve|Glove|ArmBow')  # ikut lengan
ANC_RE = re.compile(os.environ.get('ANC_BONE_REGEX') or r'^bone\d{3,5}_(?!Hair|Chest_[LR]|Earring)')  # tulang aksesori/lampiran (rambut, dada, anting tetap dinamis) (topi, bunga, tas, kain): ikut leluhur terdekat
ANKLE_RE = re.compile(os.environ.get('ANKLE_BONE_REGEX') or r'^Pants')  # rumbai/frill di mata kaki: ikut lutut/mata kaki
PROX_RE = re.compile(os.environ.get('PROX_BONE_REGEX') or r'^Cloth')  # pita/frill acak (leher, bahu, manset, garter): ikut tulang terdekat
SPINE_RE = re.compile(os.environ.get('SPINE_BONE_REGEX') or r'BBow|BackBow|DressBow|Brooch')  # pita punggung/pinggang, bros: ikut badan


class Rd:
    def __init__(s, b): s.b, s.p = b, 0
    def u(s, f):
        n = struct.calcsize(f); v = struct.unpack_from('<' + f, s.b, s.p); s.p += n
        return v if len(v) > 1 else v[0]
    def idx(s, size):
        v = struct.unpack_from({1: '<b', 2: '<h', 4: '<i'}[size], s.b, s.p)[0]; s.p += size; return v
    def text(s, enc):
        n = s.u('i'); t = s.b[s.p:s.p + n].decode(enc, 'replace'); s.p += n; return t


def parse(data):
    r = Rd(data)
    if data[:4] != b'PMX ':
        raise ValueError('bukan PMX')
    r.p = 4; ver = r.u('f'); gn = r.u('B')
    g = list(data[r.p:r.p + gn]); r.p += gn
    enc = 'utf-16-le' if g[0] == 0 else 'utf-8'
    addn, vsz, tsz, msz, bsz = g[1], g[2], g[3], g[4], g[5]
    for _ in range(4): r.text(enc)
    nv = r.u('i'); vstart = r.p; verts = []
    for _ in range(nv):
        s0 = r.p
        pos = struct.unpack_from('<3f', data, r.p); r.p += 12 + 12 + 8 + 16 * addn
        t = r.u('B'); w = []
        if t == 0: w = [(r.idx(bsz), 1.0)]
        elif t == 1:
            a, b = r.idx(bsz), r.idx(bsz); x = r.u('f'); w = [(a, x), (b, 1 - x)]
        elif t in (2, 4):
            bs = [r.idx(bsz) for _ in range(4)]; ws = [r.u('f') for _ in range(4)]; w = list(zip(bs, ws))
        elif t == 3:
            a, b = r.idx(bsz), r.idx(bsz); x = r.u('f'); r.p += 36; w = [(a, x), (b, 1 - x)]
        else:
            raise ValueError('tipe weight tidak dikenal %d' % t)
        r.p += 4  # edge scale
        verts.append((s0, r.p, pos, t, w))
    vend = r.p
    nf = r.u('i'); r.p += nf * vsz
    for _ in range(r.u('i')): r.text(enc)
    for _ in range(r.u('i')):
        r.text(enc); r.text(enc); r.p += 16 + 12 + 4 + 12 + 1 + 16 + 4
        r.idx(tsz); r.idx(tsz); r.p += 1
        flag = r.u('B'); r.idx(tsz) if flag == 0 else r.__setattr__('p', r.p + 1)
        r.text(enc); r.p += 4
    bones = []
    for _ in range(r.u('i')):
        name = r.text(enc); r.text(enc)
        pos = struct.unpack_from('<3f', data, r.p); r.p += 12
        par = r.idx(bsz); r.p += 4; fl = r.u('H')
        if fl & 1: r.idx(bsz)
        else: r.p += 12
        if fl & 0x300: r.idx(bsz); r.p += 4
        if fl & 0x400: r.p += 12
        if fl & 0x800: r.p += 24
        if fl & 0x2000: r.p += 4
        if fl & 0x20:
            r.idx(bsz); r.p += 8
            for _ in range(r.u('i')):
                r.idx(bsz)
                if r.u('B'): r.p += 24
        bones.append((name, pos, par))
    return dict(bsz=bsz, vstart=vstart, vend=vend, verts=verts, bones=bones, addn=addn)


def enc_idx(v, size):
    return struct.pack({1: '<b', 2: '<h', 4: '<i'}[size], v)


def enc_weights(w, bsz):
    w = sorted([(b, x) for b, x in w if x > 1e-6], key=lambda t: -t[1])[:4]
    tot = sum(x for _, x in w) or 1.0
    w = [(b, x / tot) for b, x in w]
    if len(w) == 1:
        return b'\x00' + enc_idx(w[0][0], bsz)
    if len(w) == 2:
        return b'\x01' + enc_idx(w[0][0], bsz) + enc_idx(w[1][0], bsz) + struct.pack('<f', w[0][1])
    while len(w) < 4: w.append((w[0][0], 0.0))
    return b'\x02' + b''.join(enc_idx(b, bsz) for b, _ in w) + struct.pack('<4f', *[x for _, x in w])


def sstep(a, b, x):
    t = max(0.0, min(1.0, (x - a) / (b - a) if b != a else 1.0))
    return t * t * (3 - 2 * t)


def fix_bytes(data, log=print):
    P = parse(data); bones = P['bones']; bsz = P['bsz']
    by = {}
    for i, (n, p, _) in enumerate(bones): by.setdefault(n.strip(), i)
    def B(n): return by.get(n)
    def pos(n): return bones[by[n]][1]
    need = ['下半身', '左足', '右足', '左ひざ', '右ひざ']
    skirt_ids = {i for i, (n, _, _) in enumerate(bones) if SKIRT_RE.search(n)}
    sleeve_ids = {i for i, (n, _, _) in enumerate(bones) if SLEEVE_RE.search(n)}
    spine_ids = {i for i, (n, _, _) in enumerate(bones) if SPINE_RE.search(n)}
    ankle_ids = {i for i, (n, _, _) in enumerate(bones) if ANKLE_RE.search(n)}
    anc_map = {}
    for i, (n, _, _) in enumerate(bones):
        if ANC_RE.search(n):
            a, hops = bones[i][2], 0
            while a >= 0 and ANC_RE.search(bones[a][0]) and hops < 64: a, hops = bones[a][2], hops + 1
            if a >= 0 and a not in anc_map: anc_map[i] = a
    if anc_map: log(f'skirt_fix: {len(anc_map)} tulang aksesori/lampiran dipindah ke leluhur terdekat')
    prox_ids = {i for i, (n, _, _) in enumerate(bones) if PROX_RE.search(n)}
    if ankle_ids or prox_ids: log(f'skirt_fix: {len(ankle_ids)} tulang frill mata kaki, {len(prox_ids)} tulang pita/frill (tulang terdekat)')
    log(f'skirt_fix: {len(skirt_ids)} tulang rok, {len(sleeve_ids)} tulang lengan/glove, {len(spine_ids)} tulang pita/bros')
    can_skirt = all(n in by for n in need)
    arms = {}
    for side in ('右', '左'):
        ns = [side + x for x in ('腕', 'ひじ', '手首')]
        if all(n in by for n in ns): arms[side] = ns
    if skirt_ids and not can_skirt: log('PERINGATAN skirt_fix: tulang kaki JP tidak lengkap, rok dilewati'); skirt_ids = set()
    spine_names = [n for n in ('上半身2', '上半身1', '上半身', '下半身') if n in by]
    if spine_ids and not ('下半身' in spine_names and len(spine_names) >= 2 and all(n in by for n in ('左足', '右足', '左ひざ', '右ひざ'))):
        log('PERINGATAN skirt_fix: tulang badan JP tidak lengkap, pita/bros dilewati'); spine_ids = set()
    if ankle_ids and not all(n in by for n in ('左ひざ', '右ひざ', '左足首', '右足首', '左足', '右足')):
        log('PERINGATAN skirt_fix: tulang kaki JP tidak lengkap, frill mata kaki dilewati'); ankle_ids = set()
    # segmen tubuh untuk pemetaan "tulang terdekat"
    segs = []
    for a, b in (('上半身', '上半身2'), ('上半身2', '首'), ('首', '頭'), ('下半身', '左足'), ('下半身', '右足'),
                 ('左肩', '左腕'), ('右肩', '右腕'), ('左腕', '左ひじ'), ('右腕', '右ひじ'), ('左ひじ', '左手首'), ('右ひじ', '右手首'),
                 ('左足', '左ひざ'), ('右足', '右ひざ'), ('左ひざ', '左足首'), ('右ひざ', '右足首')):
        if a in by and b in by: segs.append((by[a], by[b], pos(a), pos(b)))
    if prox_ids and len(segs) < 8:
        log('PERINGATAN skirt_fix: tulang tubuh JP tidak lengkap, pita/frill (terdekat) dilewati'); prox_ids = set()
    def prox_parts(vp):
        cand = []
        for ba, bb, pa, pb in segs:
            d = [pb[k] - pa[k] for k in range(3)]; L = sum(c * c for c in d) or 1e-9
            t = max(0.0, min(1.0, sum((vp[k] - pa[k]) * d[k] for k in range(3)) / L))
            q = [pa[k] + d[k] * t for k in range(3)]
            dist = math.sqrt(sum((vp[k] - q[k]) ** 2 for k in range(3)))
            cand.append((dist, ba, bb, t))
        cand.sort(key=lambda c: c[0])
        out = {}
        for dist, ba, bb, t in cand[:3]:
            w = 1.0 / (dist + 0.3) ** 2
            out[ba] = out.get(ba, 0) + w * (1 - t); out[bb] = out.get(bb, 0) + w * t
        tot = sum(out.values()) or 1.0
        return {b: x / tot for b, x in out.items()}
    # Normal vertex nol/NaN/terlalu panjang (mis. 90 vertex di material Emotion2 pada Klukai varian C/Bunny) membuat exporter
    # Studio gagal menulis bagian helm: "'b' format requires -128 <= number <= 127". Diganti normal valid.
    def bad_normal(raw_off):
        nx, ny, nz = struct.unpack_from('<3f', data, raw_off + 12)
        ln = math.sqrt(nx * nx + ny * ny + nz * nz)
        return (ln != ln) or ln < 1e-6 or ln > 1.01
    bad_nrm = {k for k, v in enumerate(P['verts']) if bad_normal(v[0])}
    if bad_nrm: log(f'skirt_fix: {len(bad_nrm)} vertex bernormal rusak (nol/NaN) diperbaiki')
    if not (skirt_ids or spine_ids or ankle_ids or prox_ids or anc_map or bad_nrm or (sleeve_ids and arms)): return data, 0
    legTop = (pos('左足')[1] + pos('右足')[1]) / 2; kneeY = (pos('左ひざ')[1] + pos('右ひざ')[1]) / 2 if can_skirt else 0
    xc = (pos('左足')[0] + pos('右足')[0]) / 2 if can_skirt else 0
    xs = abs(pos('左足')[0] - pos('右足')[0]) * 0.6 if can_skirt else 1
    sgn = 1 if can_skirt and pos('左足')[0] > pos('右足')[0] else -1
    out = [data[:P['vstart']]]; changed = 0
    for vk, (s0, s1, vp, t, w) in enumerate(P['verts']):
        nfix = vk in bad_nrm
        ws_sk = sum(x for b, x in w if b in skirt_ids)
        ws_sl = sum(x for b, x in w if b in sleeve_ids and arms)
        ws_sp = sum(x for b, x in w if b in spine_ids)
        ws_an = sum(x for b, x in w if b in ankle_ids)
        ws_px = sum(x for b, x in w if b in prox_ids)
        ws_ac = sum(x for b, x in w if b in anc_map)
        if ws_sk <= 1e-6 and ws_sl <= 1e-6 and ws_sp <= 1e-6 and ws_an <= 1e-6 and ws_px <= 1e-6 and ws_ac <= 1e-6:
            if nfix:
                out.append(data[s0:s0 + 12] + struct.pack('<3f', 0.0, 0.0, -1.0) + data[s0 + 24:s1]); changed += 1
            else:
                out.append(data[s0:s1])
            continue
        new = {}
        for b, x in w:
            if b in anc_map:
                new[anc_map[b]] = new.get(anc_map[b], 0) + x
                continue
            if b in skirt_ids or b in spine_ids or b in ankle_ids or b in prox_ids or (arms and b in sleeve_ids): continue
            new[b] = new.get(b, 0) + x
        if ws_sk > 1e-6:
            u = (legTop - vp[1]) / max(legTop - kneeY, 1e-6)
            fl = sstep(0, 0.6, u); kn = sstep(0.7, 1.3, u)
            lw = sstep(-xs, xs, (vp[0] - xc) * sgn)
            parts = {B('下半身'): 1 - fl,
                     B('左足'): fl * (1 - kn) * lw, B('右足'): fl * (1 - kn) * (1 - lw),
                     B('左ひざ'): fl * kn * lw, B('右ひざ'): fl * kn * (1 - lw)}
            for b, x in parts.items():
                new[b] = new.get(b, 0) + ws_sk * x
        if ws_sp > 1e-6:
            if vp[1] >= pos('下半身')[1]:
                ys = [(pos(n)[1], by[n]) for n in spine_names]  # tinggi -> rendah
                parts = {ys[-1][1]: 1.0}
                for (y0, b0), (y1, b1) in zip(ys, ys[1:]):
                    if y1 <= vp[1] <= y0 or (b0 == ys[0][1] and vp[1] > y0):
                        f = 0.0 if y0 == y1 else min(1.0, max(0.0, (y0 - vp[1]) / (y0 - y1)))
                        parts = {b0: 1 - f, b1: f}; break
            else:
                u = (legTop - vp[1]) / max(legTop - kneeY, 1e-6)
                fl = sstep(0, 0.6, u); kn = sstep(0.7, 1.3, u)
                lw = sstep(-xs, xs, (vp[0] - xc) * sgn)
                parts = {B('下半身'): 1 - fl,
                         B('左足'): fl * (1 - kn) * lw, B('右足'): fl * (1 - kn) * (1 - lw),
                         B('左ひざ'): fl * kn * lw, B('右ひざ'): fl * kn * (1 - lw)}
            for b, x in parts.items():
                new[b] = new.get(b, 0) + ws_sp * x
        if ws_an > 1e-6:
            # Frill mata kaki: tulang Pants aslinya anak dari ひざ (betis) -> padanan statisnya ikut betis, bukan telapak kaki.
            # Sisi kiri/kanan dari POSISI TULANG Pants dominan (bukan x vertex): sisi dalam frill dekat x=0 tidak boleh
            # tercampur ke kaki sebelahnya, kalau tidak frill tertarik melintang di antara kedua kaki.
            dom = max((x, b) for b, x in w if b in ankle_ids)[1]
            left = (bones[dom][1][0] - xc) * sgn > 0
            new[B('左ひざ' if left else '右ひざ')] = new.get(B('左ひざ' if left else '右ひざ'), 0) + ws_an
        if ws_px > 1e-6:
            for b, x in prox_parts(vp).items():
                new[b] = new.get(b, 0) + ws_px * x
        if ws_sl > 1e-6:
            dom = max((x, b) for b, x in w if b in sleeve_ids)[1]
            nm = bones[dom][0]
            # sisi ditentukan dari POSISI tulang, bukan nama: di model ini '右Sleeve' justru ada di lengan kiri (x>0)
            bx = bones[dom][1][0]
            side = '左' if (bx - xc) * sgn > 0 else '右'
            if side not in arms: side = next(iter(arms))
            a, e, wr = [bones[by[n]][1] for n in arms[side]]
            def proj(p0, p1):
                d = [p1[k] - p0[k] for k in range(3)]; L = sum(c * c for c in d) or 1e-9
                return sum((vp[k] - p0[k]) * d[k] for k in range(3)) / L
            t1 = proj(a, e)
            if t1 < 1:
                s = sstep(0, 1, t1); parts = {by[arms[side][0]]: 1 - s, by[arms[side][1]]: s}
            else:
                s = sstep(0, 1, proj(e, wr)); parts = {by[arms[side][1]]: 1 - s, by[arms[side][2]]: s}
            for b, x in parts.items():
                new[b] = new.get(b, 0) + ws_sl * x
        head = data[s0:s0 + 32 + 16 * P['addn']]
        if nfix: head = head[:12] + struct.pack('<3f', 0.0, 0.0, -1.0) + head[24:]
        out.append(head + enc_weights(list(new.items()), bsz) + data[s1 - 4:s1])
        changed += 1
    out.append(data[P['vend']:])
    log(f'skirt_fix: {changed} vertex diubah bobotnya')
    return b''.join(out), changed


def fix_model(path, workdir=None, log=print):
    """path: .pmx atau .zip berisi PMX. ZIP diekstrak ke workdir/skirtfix lalu PMX di sana dipatch.
    Mengembalikan (path_model_baru_atau_lama, jumlah_vertex_diubah)."""
    import zipfile, shutil
    path = pathlib.Path(path)
    try:
        if path.suffix.lower() == '.zip':
            dst = pathlib.Path(workdir or path.parent) / 'skirtfix'
            if dst.exists(): shutil.rmtree(dst)
            dst.mkdir(parents=True)
            with zipfile.ZipFile(path) as z:
                for info in z.infolist():
                    try: name = info.filename.encode('cp437').decode('utf-8') if info.flag_bits & 0x800 == 0 else info.filename
                    except Exception: name = info.filename
                    z.extract(info, dst)
            pmx = sorted(dst.rglob('*.pmx'), key=lambda f: -f.stat().st_size)
            if not pmx:
                log('skirt_fix: tidak ada .pmx di dalam zip, dilewati'); return path, 0
            new_path, n = fix_model(pmx[0], workdir, log)
            return (new_path, n) if n else (path, 0)
        if path.suffix.lower() != '.pmx':
            return path, 0
        data = path.read_bytes()
        new, n = fix_bytes(data, log)
        if n:
            path.with_suffix('.pmx.orig').write_bytes(data)
            path.write_bytes(new)
        return path, n
    except Exception as e:
        import traceback; traceback.print_exc()
        log('PERINGATAN skirt_fix gagal, model dipakai apa adanya:', repr(e))
        return path, 0
