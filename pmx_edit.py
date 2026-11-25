"""Edit PMX langsung (tanpa upload): poni lurus, dengan rest-pose tulang + vertex + rigid + joint ikut bergeser."""
import struct

class _R:
    def __init__(s, b): s.b = b; s.p = 0
    def u(s, fmt):
        n = struct.calcsize(fmt); v = struct.unpack_from('<' + fmt, s.b, s.p); s.p += n
        return v[0] if len(v) == 1 else v
    def u8(s): return s.u('B')
    def u16(s): return s.u('H')
    def i32(s): return s.u('i')
    def f(s): return s.u('f')
    def v3(s): return s.u('3f')
    def v4(s): return s.u('4f')
    def idx(s, size, signed):
        if size == 1: return s.u('b') if signed else s.u('B')
        if size == 2: return s.u('h') if signed else s.u('H')
        return s.u('i')
    def txt(s, enc):
        n = s.i32(); raw = s.b[s.p:s.p + n]; s.p += n
        return raw.decode('utf-16-le' if enc == 0 else 'utf-8', 'replace')

def parse_pos_offsets(d):
    """Kembalikan offset posisi (3 float) untuk vertex, bone, rigid, joint + bobot vertex + nama."""
    r = _R(d); assert d[:4] == b'PMX '; r.p = 4
    r.f(); g = r.u8(); gl = [r.u8() for _ in range(g)]
    enc, addUV = gl[0], gl[1]; vs, ts, ms, bs, mos, rs = gl[2], gl[3], gl[4], gl[5], gl[6], gl[7]
    for _ in range(4): r.txt(enc)
    nv = r.i32(); V = []
    for _ in range(nv):
        pos_off = r.p; pos = r.v3(); r.v3(); r.u('2f'); r.u('%df' % (4 * addUV)); t = r.u8()
        slots = []
        def take(sz=bs, sg=False):
            off = r.p; v = r.idx(sz, sg); slots.append((off, v)); return v
        if t == 0: take(bs, False); wts = None
        elif t == 1:
            a = take(bs, False); b_ = take(bs, False); wt = r.f(); wts = [wt, 1 - wt]
        elif t == 2:
            for _k in range(4): take(bs, False)
            wts = list(r.u('4f'))
        elif t == 3:
            a = take(bs, False); b_ = take(bs, False); wt = r.f(); r.v3(); r.v3(); r.v3(); wts = [wt, 1 - wt]
        elif t == 4:
            for _k in range(4): take(bs, False)
            wts = list(r.u('4f'))
        else: raise ValueError('weight type')
        if t == 0: wts = [1.0]
        r.f()
        V.append((pos_off, pos, slots, wts))
    nf = r.i32(); faces = [r.idx(vs, False) for _ in range(nf)]
    nt = r.i32(); [r.txt(enc) for _ in range(nt)]
    nm = r.i32()
    for _ in range(nm):
        r.txt(enc); r.txt(enc); r.u('4f'); r.u('3f'); r.f(); r.u('3f'); r.u8(); r.u('4f'); r.f()
        r.idx(ts, True); r.idx(ts, True); r.u8(); st = r.u8()
        if st == 0: r.idx(ts, True)
        else: r.u8()
        r.txt(enc); r.i32()
    nb = r.i32(); B = []
    for i in range(nb):
        name = r.txt(enc); r.txt(enc); pos_off = r.p; pos = r.v3(); parent = r.idx(bs, True)
        r.i32(); flag = r.u16()
        if flag & 0x0001: r.idx(bs, True)
        else: r.v3()
        if flag & 0x0100 or flag & 0x0200: r.idx(bs, True); r.f()
        if flag & 0x0400: r.v3()
        if flag & 0x0800: r.u('6f')
        if flag & 0x2000: r.i32()
        if flag & 0x0020:
            r.idx(bs, True); r.i32(); r.f(); n = r.i32()
            for _k in range(n):
                r.idx(bs, True)
                if r.u8(): r.v3(); r.v3()
        B.append(dict(i=i, name=name, pos_off=pos_off, pos=pos, parent=parent))
    nmo = r.i32()
    for _ in range(nmo):
        r.txt(enc); r.txt(enc); r.u8(); mt = r.u8(); n = r.i32()
        for _k in range(n):
            if mt == 0: r.idx(mos, True); r.f()
            elif mt == 1: r.idx(vs, False); r.v3()
            elif mt == 2: r.idx(bs, True); r.v3(); r.v4()
            elif 3 <= mt <= 7: r.idx(vs, False); r.v4()
            elif mt == 8: r.idx(ms, True); r.u8(); r.u('4f'); r.v3(); r.f(); r.v3(); r.v4(); r.f(); r.v4(); r.v4(); r.v4()
    nd = r.i32()
    for _ in range(nd):
        r.txt(enc); r.txt(enc); r.u8(); n = r.i32()
        for _k in range(n):
            t = r.u8(); r.idx(bs if t == 0 else mos, True)
    nr = r.i32(); RG = []
    for i in range(nr):
        name = r.txt(enc); r.txt(enc); bi = r.idx(bs, True); r.u8(); r.u16(); r.u8()
        r.v3(); pos_off = r.p; pos = r.v3(); r.v3(); r.f(); r.f(); r.f(); r.f(); r.f(); r.u8()
        RG.append(dict(i=i, name=name, bone=bi, pos_off=pos_off, pos=pos))
    nj = r.i32(); JT = []
    for i in range(nj):
        name = r.txt(enc); r.txt(enc); r.u8(); a = r.idx(rs, True); b_ = r.idx(rs, True)
        pos_off = r.p; pos = r.v3(); r.v3(); r.v3(); r.v3(); r.v3(); r.v3(); r.v3(); r.v3()
        JT.append(dict(i=i, name=name, a=a, b=b_, pos_off=pos_off, pos=pos))
    return dict(V=V, faces=faces, B=B, RG=RG, JT=JT, nv=nv, nb=nb, nr=nr, nj=nj, vs=vs, bs=bs)

def poni_lurus(d):
    """Luruskan chain Fhair_* (poni): tiap tulang diletakkan di atas akar chain (X,Z sama), Y tetap.
    Vertex yang terikat tulang ini, rigid & joint ikut bergeser (delta sama), jadi tetap menempel."""
    info = parse_pos_offsets(d)
    B = info['B']; idx = {b['i']: b for b in B}
    fh = [b for b in B if b['name'].startswith('Fhair_')]
    delta = {}     # bone i -> (dx,dy,dz)
    for b in fh:
        p = idx.get(b['parent'])
        if p is not None and p['name'].startswith('Fhair_'):
            continue               # bukan akar chain
        # kumpulkan chain turun dari akar ini
        stack = [b]; chain = []
        while stack:
            cur = stack.pop(); chain.append(cur)
            for c in fh:
                if c['parent'] == cur['i']: stack.append(c)
        root = b['pos']
        for c in chain:
            if c is b: continue
            tgt = (root[0], c['pos'][1], root[2])
            delta[c['i']] = tuple(tgt[k] - c['pos'][k] for k in range(3))
    if not delta:
        return d, 0
    out = bytearray(d)
    # tulang
    for bi, dl in delta.items():
        bone = idx[bi]
        newp = tuple(bone['pos'][k] + dl[k] for k in range(3))
        struct.pack_into('<3f', out, bone['pos_off'], *newp)
    # vertex: geser dengan rata-rata delta bobot tulang Fhair
    moved_v = 0
    for pos_off, pos, slots, wts in info['V']:
        dv = [0.0, 0.0, 0.0]; hit = False
        for k, (off, bi) in enumerate(slots):
            if bi in delta:
                w = wts[k] if wts is not None and k < len(wts) else 1.0
                for c_ in range(3): dv[c_] += w * delta[bi][c_]
                hit = True
        if hit:
            struct.pack_into('<3f', out, pos_off, *(pos[c_] + dv[c_] for c_ in range(3))); moved_v += 1
    # rigid & joint: ikut tulang yang terikat (rigid) / rigid A (joint)
    for rg in info['RG']:
        if rg['bone'] in delta:
            dl = delta[rg['bone']]
            struct.pack_into('<3f', out, rg['pos_off'], *(rg['pos'][c_] + dl[c_] for c_ in range(3)))
    rigid_bone = {rg['i']: rg['bone'] for rg in info['RG']}
    for jt in info['JT']:
        bi = rigid_bone.get(jt['a'])
        if bi in delta:
            dl = delta[bi]
            struct.pack_into('<3f', out, jt['pos_off'], *(jt['pos'][c_] + dl[c_] for c_ in range(3)))
    return bytes(out), len(delta)
