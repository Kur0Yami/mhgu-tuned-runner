"""Dukungan model FBX untuk runner MHGU Tuned (Studio asli sudah bisa baca FBX lewat mhgu-fbx-reader/ufbx).

Yang ditambahkan di sini (semua no-op kalau modelnya PMX):
  prepare(model, W)       ZIP berisi FBX -> diekstrak, satu FBX dipilih, dibungkus ulang jadi <nama-fbx>.zip
                          (hanya satu model + nama ZIP = nama FBX, supaya Studio tidak memunculkan dialog pilih model).
  guess_biped(items)      pemetaan 18 sendi untuk rangka 3ds Max Biped (Bip001_*) dan Mixamo (mixamorig:*).
  apply_textures(...)     FBX hasil ekstrak game (Unity) tidak membawa referensi tekstur. Peta warna diambil dari
                          Materials/<material>.json (_BaseMap) lalu dipasang ke tiap material lewat 'set materials'.
                          Alpha tekstur Unity biasanya data (mask), bukan transparansi -> dibuang (RGB opaque),
                          kecuali material memakai _AlphaClip.
  fix_binary_fbx(path)    FBX hasil ekstrak game sering berakhir dengan node 'Takes' kosong tanpa null-record penutup.
                          ufbx (pembaca FBX Studio) lalu salah menganggap null penutup file sebagai milik 'Takes' dan membaca
                          footer sebagai node -> "ufbx error: Failed to load" (Bad value type). Ditambal dengan menyisipkan
                          satu null-record setelah node terakhir yang tidak punya anak.
  extra_hide()            mesh overlay bayangan (shader *OverlayShadow*) disembunyikan.

Env (opsional): MODEL_PMX = bagian nama FBX bila ZIP berisi banyak FBX (kosong = FBX terbesar),
                LITE=1 + LITE_MAX_TEX = perkecil tekstur, FBX_DEBUG=1 = log tambahan.
"""
import json, os, pathlib, re, shutil, subprocess, sys, zipfile

STATE = {'on': False, 'dir': None, 'fbx': None, 'tex': {}, 'mats': {}, 'hide': []}
IMG_EXT = {'.png', '.jpg', '.jpeg', '.tga', '.bmp', '.dds', '.webp'}
BASE_KEYS = ('_BaseMap', '_MainTex', '_BaseColorMap', '_BaseTex', '_Diffuse', '_DiffuseMap', '_AlbedoMap')


def _log(*a):
    print('[fbx]', *a, flush=True)


# ---------------------------------------------------------------- tambal FBX biner untuk ufbx
def fix_binary_fbx(path):
    """Sisipkan null-record setelah node top-level terakhir bila node itu tidak punya anak. True bila file diubah."""
    import struct
    path = pathlib.Path(path)
    d = path.read_bytes()
    if not d.startswith(b'Kaydara FBX Binary  \x00\x1a\x00') or len(d) < 40:
        return False
    ver = struct.unpack_from('<I', d, 23)[0]
    big = ver >= 7500
    hdr = 25 if big else 13
    fmt = '<QQQ' if big else '<III'
    p, last = 27, None
    while p + hdr <= len(d):
        end, nvals, plen = struct.unpack_from(fmt, d, p)
        nlen = d[p + hdr - 1]
        if end == 0 and nlen == 0:
            break  # null-record penutup daftar top-level
        if end <= p or end > len(d):
            return False  # struktur tak dikenal: jangan disentuh
        last = (p, end, nlen, plen)
        p = end
    else:
        return False
    if last is None:
        return False
    st, end, nlen, plen = last
    if end != st + hdr + nlen + plen:
        return False  # node terakhir sudah punya anak/terminator
    out = bytearray(d)
    struct.pack_into('<Q' if big else '<I', out, st, end + hdr)
    out[end:end] = b'\0' * hdr
    path.write_bytes(bytes(out))
    _log(f'{path.name}: null-record ditambahkan setelah node terakhir ({d[st + hdr:st + hdr + nlen].decode("latin1")}) agar terbaca ufbx')
    return True


# ---------------------------------------------------------------- ZIP -> satu FBX
def _zip_name(info):
    name = info.filename
    if not info.flag_bits & 0x800 and not name.isascii():  # nama non-UTF8: pulihkan
        raw = name.encode('cp437')
        for e in ('utf-8', 'cp932', 'gbk'):
            try:
                return raw.decode(e)
            except UnicodeDecodeError:
                pass
    return name


def prepare(model, W):
    """Kembalikan path model yang dipakai Studio (ZIP baru bila FBX terdeteksi, kalau tidak model asli)."""
    model = pathlib.Path(model)
    STATE.update(on=False, dir=None, fbx=None, tex={}, mats={}, hide=[])
    try:
        if model.suffix.lower() == '.fbx':
            root = pathlib.Path(W) / 'fbx_src'
            if root.exists():
                shutil.rmtree(root)
            root.mkdir(parents=True)
            shutil.copy2(model, root / model.name)
            return _finish(root, model.name, W)
        if model.suffix.lower() != '.zip':
            return model
        with zipfile.ZipFile(model) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            names = {i: _zip_name(i) for i in infos}
            fbx = [n for n in names.values() if n.lower().endswith('.fbx')]
            pmx = [n for n in names.values() if n.lower().endswith('.pmx')]
            if not fbx:
                return model
            want = (os.environ.get('MODEL_PMX') or '').strip().lower()
            if pmx and not (want and any(want in n.lower() for n in fbx)):
                _log('ZIP berisi PMX dan FBX: PMX dipakai (isi model_pmx dengan bagian nama FBX untuk memakai FBX)')
                return model
            root = pathlib.Path(W) / 'fbx_src'
            if root.exists():
                shutil.rmtree(root)
            root.mkdir(parents=True)
            for info, name in names.items():
                dst = (root / name).resolve()
                if root.resolve() not in dst.parents:
                    continue  # cegah path traversal
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(z.read(info))
        sizes = {n: (root / n).stat().st_size for n in fbx}
        hit = [n for n in sorted(fbx) if want and want in n.lower()]
        pick = hit[0] if hit else max(fbx, key=lambda n: sizes[n])
        if len(fbx) > 1:
            _log(f'{len(fbx)} FBX di ZIP, dipakai {pick} (ganti lewat model_pmx): {sorted(fbx)}')
        return _finish(root, pick, W)
    except Exception as e:
        import traceback
        traceback.print_exc()
        _log('persiapan FBX gagal, model dipakai apa adanya:', repr(e))
        STATE['on'] = False
        return model

import math as _math_fk


def _rx(a):
    c, s = _math_fk.cos(a), _math_fk.sin(a)
    return [[1, 0, 0], [0, c, -s], [0, s, c]]


def _ry(a):
    c, s = _math_fk.cos(a), _math_fk.sin(a)
    return [[c, 0, s], [0, 1, 0], [-s, 0, c]]


def _rz(a):
    c, s = _math_fk.cos(a), _math_fk.sin(a)
    return [[c, -s, 0], [s, c, 0], [0, 0, 1]]


def _mm(A, B):
    return [[sum(A[i][k] * B[k][j] for k in range(3)) for j in range(3)] for i in range(3)]

# ---------------------------------------------------------------- tekuk jari lewat vertex (bake)
# Studio memperlakukan geometri FBX sebagai pose bind; memutar tulang saja tidak terlihat.
# Vertex yang dibobot ke tulang jari ditekuk langsung, lalu normalnya ikut diputar. Tulang tetap lurus.
# Pure Python (tanpa numpy). Hanya array Vertices/Normals yang berubah; struktur lain ditulis ulang apa adanya.
import struct, zlib, math


_FBX_NULL13 = b'\x00' * 13

class _FbxNode:
    __slots__ = ('name', 'props', 'children', 'null')
    def __init__(self, name, props=None, children=None, null=False):
        self.name = name; self.props = props or []; self.children = children or []; self.null = null
    def child(self, name):
        for c in self.children:
            if c.name == name: return c
        return None
    def all(self, name):
        return [c for c in self.children if c.name == name]

def _fbxio_read_prop(d, p):
    t = chr(d[p]); p += 1
    if t == 'Y': return (t, struct.unpack_from('<h', d, p)[0]), p + 2
    if t == 'C': return (t, d[p]), p + 1
    if t == 'I': return (t, struct.unpack_from('<i', d, p)[0]), p + 4
    if t == 'F': return (t, struct.unpack_from('<f', d, p)[0]), p + 4
    if t == 'D': return (t, struct.unpack_from('<d', d, p)[0]), p + 8
    if t == 'L': return (t, struct.unpack_from('<q', d, p)[0]), p + 8
    if t in 'SR':
        n = struct.unpack_from('<I', d, p)[0]; p += 4
        return (t, bytes(d[p:p + n])), p + n
    if t in 'fdliб' or t in 'fdli' or t == 'b':
        n, enc, cl = struct.unpack_from('<III', d, p); p += 12
        raw = bytes(d[p:p + cl]); p += cl
        if enc == 1: raw = zlib.decompress(raw)
        if t == 'b':
            return (t, list(raw[:n])), p
        fmt = {'f': 'f', 'd': 'd', 'l': 'q', 'i': 'i'}[t]
        return (t, list(struct.unpack('<%d%s' % (n, fmt), raw[:n * struct.calcsize(fmt)]))), p
    raise ValueError('tipe properti tidak dikenal: ' + t)

def _fbxio_read_node(d, p):
    end, npr, plen = struct.unpack_from('<III', d, p)
    nl = d[p + 12]
    if end == 0 and npr == 0 and plen == 0 and nl == 0:
        return None, p + 13
    name = d[p + 13:p + 13 + nl].decode('utf-8', 'replace')
    q = p + 13 + nl
    props = []
    for _ in range(npr):
        v, q = _fbxio_read_prop(d, q)
        props.append(v)
    kids = []
    null = False
    while q < end:
        c, q2 = _fbxio_read_node(d, q)
        if c is None:
            null = True; q = q2
            break
        kids.append(c); q = q2
    return _FbxNode(name, props, kids, null), end

def _fbxio_parse(data):
    d = bytes(data)
    assert d[:20] == b'Kaydara FBX Binary  ', 'bukan FBX biner'
    ver = struct.unpack_from('<I', d, 23)[0]
    assert ver < 7500, 'hanya format 7400'
    p = 27
    top = []
    top_null = False
    while p < len(d) - 25:
        n, q = _fbxio_read_node(d, p)
        if n is None:
            top_null = True; p = q
            break
        top.append(n); p = q
    return {'header': d[:27], 'top': top, 'top_null': top_null, 'footer': d[p:]}

def _fbxio_enc_prop(v):
    t, val = v
    if t == 'Y': return struct.pack('<h', val)
    if t == 'C': return b'C' + bytes([val]) if False else bytes([val])
    if t == 'I': return struct.pack('<i', val)
    if t == 'F': return struct.pack('<f', val)
    if t == 'D': return struct.pack('<d', val)
    if t == 'L': return struct.pack('<q', val)
    if t in 'SR': return struct.pack('<I', len(val)) + val
    if t == 'b':
        return struct.pack('<III', len(val), 0, len(val)) + bytes(val)
    fmt = {'f': 'f', 'd': 'd', 'l': 'q', 'i': 'i'}[t]
    raw = struct.pack('<%d%s' % (len(val), fmt), *val)
    return struct.pack('<III', len(val), 0, len(raw)) + raw

def _fbxio_enc_node(n, pos):
    nameb = n.name.encode('utf-8')
    propsb = b''.join(bytes([ord(v[0])]) + _fbxio_enc_prop(v) for v in n.props)
    hdr = 13 + len(nameb)
    cur = pos + hdr + len(propsb)
    kidsb = b''
    for c in n.children:
        cb = _fbxio_enc_node(c, cur)
        kidsb += cb; cur += len(cb)
    if n.children or n.null:
        kidsb += _FBX_NULL13; cur += 13
    end = pos + hdr + len(propsb) + len(kidsb)
    head = struct.pack('<III', end, len(n.props), len(propsb)) + bytes([len(nameb)]) + nameb
    return head + propsb + kidsb

def _fbxio_serialize(tree):
    out = bytearray(tree['header'])
    pos = len(out)
    for n in tree['top']:
        b = _fbxio_enc_node(n, pos)
        out += b; pos += len(b)
    if tree['top_null']:
        out += _FBX_NULL13
    out += tree['footer']
    return bytes(out)

import math

_BK_FRAC = {'': 0.5, '1': 0.8, '2': 0.5}   # pangkal, tengah, ujung

def _bk_m_from_col(a):   # FBX matriks kolom-mayor -> baris
    return [[a[c * 4 + r] for c in range(4)] for r in range(4)]

def _bk_mm(A, B):
    return [[sum(A[i][k] * B[k][j] for k in range(4)) for j in range(4)] for i in range(4)]

def _bk_inv_rigid(M):
    R = [[M[j][i] for j in range(3)] for i in range(3)]  # R^T
    t = [M[0][3], M[1][3], M[2][3]]
    tt = [-sum(R[i][k] * t[k] for k in range(3)) for i in range(3)]
    return [R[0] + [tt[0]], R[1] + [tt[1]], R[2] + [tt[2]], [0, 0, 0, 1.0]]

def _bk_rz(th):
    c, s = math.cos(th), math.sin(th)
    return [[c, -s, 0, 0], [s, c, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1.0]]

def _bk_app(M, v):
    return [M[0][0]*v[0]+M[0][1]*v[1]+M[0][2]*v[2]+M[0][3],
            M[1][0]*v[0]+M[1][1]*v[1]+M[1][2]*v[2]+M[1][3],
            M[2][0]*v[0]+M[2][1]*v[1]+M[2][2]*v[2]+M[2][3]]

def _bk_app3(M, v):  # rotasi saja
    return [M[0][0]*v[0]+M[0][1]*v[1]+M[0][2]*v[2],
            M[1][0]*v[0]+M[1][1]*v[1]+M[1][2]*v[2],
            M[2][0]*v[0]+M[2][1]*v[1]+M[2][2]*v[2]]

def _bk_walk(node, out):
    out.append(node)
    for c in node.children:
        _bk_walk(c, out)
    return out

def _bake_tree(tree, curl, log=print):
    """Tekuk vertex mesh untuk tulang jari (bind pose tetap). Mengubah tree in-place. Mengembalikan jumlah vertex yang berubah."""
    nodes = []
    for t in tree['top']:
        _bk_walk(t, nodes)
    objs = next(n for n in tree['top'] if n.name == 'Objects')
    conns = next(n for n in tree['top'] if n.name == 'Connections')
    models = {}
    for o in objs.children:
        if o.name == 'Model':
            models[o.props[0][1]] = o.props[1][1].split(b'\x00\x01')[0].decode('utf-8', 'replace')
    # bone -> TL (bind world), cluster -> bone
    cluster_nodes = {}
    for o in objs.children:
        if o.name == 'Deformer' and len(o.props) > 2 and o.props[2][1] == b'Cluster':
            cluster_nodes[o.props[0][1]] = o
    bone_of = {}
    skin_of = {}
    geo_of_skin = {}
    for c in conns.children:
        if c.props[0][1] != b'OO': continue
        ch, pa = c.props[1][1], c.props[2][1]
        if ch in models and pa in cluster_nodes:
            bone_of[pa] = models[ch]
        if ch in cluster_nodes:
            skin_of[ch] = pa
    tl_of = {}
    for cid, cn in cluster_nodes.items():
        tl = cn.child('TransformLink')
        if tl is not None and cid in bone_of:
            tl_of.setdefault(bone_of[cid], _bk_m_from_col(tl.props[0][1]))
    # rantai jari yang ditekuk: base -> mid -> tip
    sides = ('L', 'R')
    bent = {}  # nama bone -> matriks dunia baru (4x4)
    for side in sides:
        for dg in (1, 2, 3, 4):
            base = f'Bip001_{side}_Finger{dg}'
            mid = base + '1'
            tip = base + '2'
            if not all(n in tl_of for n in (base, mid, tip)):
                continue
            W0b, W0m, W0t = tl_of[base], tl_of[mid], tl_of[tip]
            Wb = _bk_mm(W0b, _bk_rz(math.radians(curl * _BK_FRAC[''])))
            rel_m = _bk_mm(_bk_inv_rigid(W0b), W0m)
            Wm = _bk_mm(_bk_mm(Wb, rel_m), _bk_rz(math.radians(curl * _BK_FRAC['1'])))
            rel_t = _bk_mm(_bk_inv_rigid(W0m), W0t)
            Wt = _bk_mm(_bk_mm(Wm, rel_t), _bk_rz(math.radians(curl * _BK_FRAC['2'])))
            for nm, W in ((base, Wb), (mid, Wm), (tip, Wt)):
                bent[nm] = _bk_mm(W, _bk_inv_rigid(tl_of[nm]))   # matriks skin
    if not bent:
        log('_bake_tree jari: tidak ada tulang jari yang cocok')
        return 0
    # skin per geometri
    total = 0
    skin_clusters = {}
    for cid, sid in skin_of.items():
        skin_clusters.setdefault(sid, []).append(cid)
    geo_ids = {}
    for o in objs.children:
        if o.name == 'Geometry' and len(o.props) > 2 and o.props[2][1] == b'Mesh':
            geo_ids[o.props[0][1]] = o
    skin_to_geo = {}
    for c in conns.children:
        if c.props[0][1] == b'OO' and c.props[1][1] in skin_clusters and c.props[2][1] in geo_ids:
            skin_to_geo[c.props[1][1]] = c.props[2][1]
    for sid, cids in skin_clusters.items():
        gid = skin_to_geo.get(sid)
        if gid is None: continue
        geo = geo_ids[gid]
        verts_node = geo.child('Vertices')
        if verts_node is None: continue
        V = list(verts_node.props[0][1])
        nv = len(V) // 3
        acc = {}  # vertex -> list of (matriks, bobot)
        for cid in cids:
            bn = bone_of.get(cid)
            if bn not in bent: continue
            cn = cluster_nodes[cid]
            idx = cn.child('Indexes'); wts = cn.child('Weights')
            if idx is None or wts is None: continue
            for vi, w in zip(idx.props[0][1], wts.props[0][1]):
                acc.setdefault(vi, []).append((bent[bn], w))
        if not acc: continue
        for vi, lst in acc.items():
            x, y, z = V[vi*3], V[vi*3+1], V[vi*3+2]
            dx = dy = dz = 0.0
            for M, w in lst:
                px, py, pz = _bk_app(M, [x, y, z])
                dx += w * (px - x); dy += w * (py - y); dz += w * (pz - z)
            V[vi*3] = x + dx; V[vi*3+1] = y + dy; V[vi*3+2] = z + dz
            total += 1
        verts_node.props[0] = ('d', V)
        # normal
        ln = geo.child('LayerElementNormal')
        if ln is not None:
            nn = ln.child('Normals')
            mapping = ln.child('MappingInformationType')
            mtype = mapping.props[0][1].decode() if mapping is not None else 'ByPolygonVertex'
            pvi_node = geo.child('PolygonVertexIndex')
            pvi = list(pvi_node.props[0][1]) if pvi_node is not None else []
            N = list(nn.props[0][1])
            nrm_count = len(N) // 3
            for k in range(nrm_count):
                if mtype == 'ByVertice':
                    vi = k
                else:
                    if k >= len(pvi): break
                    vi = pvi[k]
                    if vi < 0: vi = ~vi
                if vi not in acc: continue
                nx, ny, nz = N[k*3], N[k*3+1], N[k*3+2]
                dx = dy = dz = 0.0
                for M, w in acc[vi]:
                    rx, ry, rz = _bk_app3(M, [nx, ny, nz])
                    dx += w * (rx - nx); dy += w * (ry - ny); dz += w * (rz - nz)
                ox, oy, oz = nx + dx, ny + dy, nz + dz
                L = math.sqrt(ox*ox + oy*oy + oz*oz) or 1.0
                N[k*3], N[k*3+1], N[k*3+2] = ox/L, oy/L, oz/L
            nn.props[0] = ('d', N)
    log(f'bake jari: {len(bent)} tulang, {total} vertex/bagian diubah, curl={curl:g}')
    return total


def _finger_curl_from_env():
    import json as _j
    try:
        v = (_j.loads(os.environ.get('PHYSICS_REGIONS') or '{}') or {}).get('_finger_curl')
        return max(0.0, min(80.0, float(v))) if v not in (None, '') else 0.0
    except Exception:
        return 0.0

# ---------------------------------------------------------------- pindahkan akar tulang jubah dari Spine2 ke Root
def _rp_rx(a):
    c, s = math.cos(a), math.sin(a); return [[1,0,0,0],[0,c,-s,0],[0,s,c,0],[0,0,0,1.0]]
def _rp_ry(a):
    c, s = math.cos(a), math.sin(a); return [[c,0,s,0],[0,1,0,0],[-s,0,c,0],[0,0,0,1.0]]
def _rp_rz(a):
    c, s = math.cos(a), math.sin(a); return [[c,-s,0,0],[s,c,0,0],[0,0,1,0],[0,0,0,1.0]]
def _rp_mm(A,B):
    return [[sum(A[i][k]*B[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
def _rp_inv(M):
    R=[[M[j][i] for j in range(3)] for i in range(3)]
    t=[M[0][3],M[1][3],M[2][3]]
    tt=[-sum(R[i][k]*t[k] for k in range(3)) for i in range(3)]
    return [R[0]+[tt[0]],R[1]+[tt[1]],R[2]+[tt[2]],[0,0,0,1.0]]

def _rp_pnode(model, name):
    p70 = model.child('Properties70')
    if p70 is None: return None
    for pn in p70.children:
        if pn.name == 'P' and pn.props and pn.props[0][1] == name:
            return pn
    return None

def _rp_lcl(model):
    T = [0.0,0.0,0.0]; R = [0.0,0.0,0.0]; S = [1.0,1.0,1.0]
    for key, arr in ((b'Lcl Translation', T), (b'Lcl Rotation', R), (b'Lcl Scaling', S)):
        pn = _rp_pnode(model, key)
        if pn is not None:
            for k in range(3): arr[k] = float(pn.props[4+k][1])
    M = _rp_mm(_rp_mm(_rp_mm(_rp_mat_t(T), _rp_rz(math.radians(R[2]))), _rp_ry(math.radians(R[1]))), _rp_rx(math.radians(R[0])))
    for i in range(3):
        M[i][0]*=S[0]; M[i][1]*=S[1]; M[i][2]*=S[2]
    return M
def _rp_mat_t(T):
    return [[1,0,0,T[0]],[0,1,0,T[1]],[0,0,1,T[2]],[0,0,0,1.0]]

def reparent_cloth_roots(tree, log=print):
    objs = next(n for n in tree['top'] if n.name == 'Objects')
    conns = next(n for n in tree['top'] if n.name == 'Connections')
    models = {}
    for o in objs.children:
        if o.name == 'Model':
            models[o.props[0][1]] = (o.props[1][1].split(b'\x00\x01')[0].decode('utf-8','replace'), o)
    byname = {v[0]: k for k, v in models.items()}
    if 'Root' not in byname or 'Bip001_Spine2' not in byname:
        log('reparent: Root/Bip001_Spine2 tidak ditemukan'); return 0
    root_id = byname['Root']; sp2_id = byname['Bip001_Spine2']
    roots = [k for k, v in models.items() if re.match(r'^clothes_pifeng_[LRM]_[ab]_0_jnt$', v[0]) and k in models]
    # rekam hubungan parent (child -> conn record)
    parent_rec = {}
    for c in conns.children:
        if c.props[0][1] == b'OO' and c.props[1][1] in models and c.props[2][1] in models:
            parent_rec[c.props[1][1]] = c
    def world(mid, seen=0):
        M = _rp_lcl(models[mid][1])
        if mid in parent_rec and seen < 64:
            pid = parent_rec[mid].props[2][1]
            M = _rp_mm(world(pid, seen+1), M)
        return M
    # hitung lokal baru dulu (pakai hierarki lama)
    new_local = {}
    W_root = world(root_id)
    Wi_root = _rp_inv(W_root)
    for rid in roots:
        Wb = world(rid)
        new_local[rid] = _rp_mm(Wi_root, Wb)
    # ubah hubungan dan lokal
    moved = 0
    for rid, L in new_local.items():
        rec = parent_rec.get(rid)
        if rec is None or rec.props[2][1] != sp2_id:
            continue
        rec.props[2] = ('L', root_id)
        t = [L[0][3], L[1][3], L[2][3]]
        ry = math.degrees(math.asin(max(-1.0, min(1.0, -L[2][0]))))
        rx = math.degrees(math.atan2(L[2][1], L[2][2]))
        rz = math.degrees(math.atan2(L[1][0], L[0][0]))
        for key, vals in ((b'Lcl Translation', t), (b'Lcl Rotation', [rx, ry, rz])):
            pn = _rp_pnode(models[rid][1], key)
            if pn is not None:
                for k in range(3): pn.props[4+k] = ('D', float(vals[k]))
        moved += 1
    log(f'reparent: {moved} akar tulang jubah dipindah dari Bip001_Spine2 ke Root')
    return moved



def _cloth_reparent_from_env():
    import json as _j
    try:
        v = (_j.loads(os.environ.get('PHYSICS_REGIONS') or '{}') or {}).get('_cloth_reparent')
        return str(v).strip() in ('1', 'true', 'yes')
    except Exception:
        return False


def bake_fingers(path, curl=None):
    """Tekuk vertex jari (kalau _finger_curl > 0) dan/atau pindahkan akar tulang jubah ke Root (kalau _cloth_reparent=1)."""
    if curl is None:
        curl = _finger_curl_from_env()
    reparent = _cloth_reparent_from_env()
    if (not curl or curl <= 0) and not reparent:
        return 0
    t = _fbxio_parse(open(path, 'rb').read())
    n = 0
    if reparent:
        n += reparent_cloth_roots(t, log=_log)
    if curl and curl > 0:
        b = _bake_tree(t, curl, log=_log)
        if b:
            _log(f'tekuk jari (vertex): {b} vertex, curl={curl:g} (pangkal {0.5*curl:g}, tengah {0.8*curl:g}, ujung {0.5*curl:g} derajat)')
        n += b
    if n:
        open(path, 'wb').write(_fbxio_serialize(t))
    return n


def _finish(root, pick, W):
    pick_path = (root / pick)
    try:
        fix_binary_fbx(pick_path)
    except Exception as e:
        _log('tambal FBX dilewati:', repr(e))
    try:
        bake_fingers(pick_path)  # no-op kalau _finger_curl kosong/0
    except Exception as e:
        _log('bake jari dilewati:', repr(e))
    stem = pick_path.stem
    out = pathlib.Path(W) / (re.sub(r'[^A-Za-z0-9._-]+', '_', stem) + '.zip')
    skip = {p.resolve() for p in root.rglob('*') if p.is_file() and p.suffix.lower() in ('.fbx', '.pmx') and p.resolve() != pick_path.resolve()}
    with zipfile.ZipFile(out, 'w') as zo:
        for p in sorted(root.rglob('*')):
            if not p.is_file() or p.resolve() in skip:
                continue
            ct = zipfile.ZIP_STORED if p.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp') else zipfile.ZIP_DEFLATED
            zo.write(p, p.relative_to(root).as_posix(), compress_type=ct)
    tex = {}
    for p in root.rglob('*'):
        if p.is_file() and p.suffix.lower() in IMG_EXT:
            tex.setdefault(p.stem.lower(), p)
    mats = {}
    for p in root.rglob('*.json'):
        try:
            d = json.loads(p.read_text('utf-8-sig'))
        except Exception:
            continue
        if isinstance(d, dict) and isinstance(d.get('m_SavedProperties'), dict):
            mats[p.stem.lower()] = d
            for k in ('m_Name', 'Name'):
                if isinstance(d.get(k), str) and d[k]:
                    mats.setdefault(d[k].lower(), d)
    hide = []
    if any('shadow' in str((d.get('m_Shader') or {}).get('Name', '')).lower() and 'overlay' in str((d.get('m_Shader') or {}).get('Name', '')).lower() for d in mats.values()):
        hide = ['shadow']
    STATE.update(on=True, dir=root, fbx=pick, tex=tex, mats=mats, hide=hide)
    _log(f'FBX terdeteksi: {pick} | ZIP untuk Studio: {out.name} ({out.stat().st_size // 1048576} MB) | '
         f'{len(tex)} tekstur, {len(set(id(v) for v in mats.values()))} JSON material, sembunyikan mesh: {hide}')
    return out


def active():
    return bool(STATE['on'])


def extra_hide():
    return list(STATE['hide']) if STATE['on'] else []


# ---------------------------------------------------------------- pemetaan sendi (Biped / Mixamo)
_P = r'(?:bip\d*|mixamorig\d*|biped\d*)[_: .]*'
_S = r'(?:(?P<l>l|left)|(?P<r>r|right))[_: .]*'
_CENTER = {
    'hips': [_P + r'(?:pelvis|hips?)'],
    'spine': [_P + r'spine'],
    'neck': [_P + r'neck'],
    'head': [_P + r'head'],
}
_SIDED = {
    'shoulder': [_P + _S + r'(?:clavicle|shoulder)'],
    'upper_arm': [_P + _S + r'(?:upperarm|arm)'],
    'forearm': [_P + _S + r'fore[_ ]?arm'],
    'hand': [_P + _S + r'hand'],
    'thigh': [_P + _S + r'(?:thigh|upleg)'],
    'shin': [_P + _S + r'(?:calf|leg)'],
    'foot': [_P + _S + r'foot'],
}


def guess_biped(items):
    """items = [(index, nama, parent)]. Kembalikan {kunci: index} bila ke-18 sendi ketemu, kalau tidak None."""
    out = {}
    for idx, name, _ in items:
        n = str(name).strip()
        for key, pats in _CENTER.items():
            if any(re.fullmatch(p, n, re.I) for p in pats):
                out.setdefault(key, idx)
        for key, pats in _SIDED.items():
            for p in pats:
                m = re.fullmatch(p, n, re.I)
                if m:
                    out.setdefault(f"{key}_{'L' if m.group('l') else 'R'}", idx)
    need = ['hips', 'spine', 'neck', 'head'] + [f'{k}_{s}' for k in _SIDED for s in 'LR']
    if all(k in out for k in need):
        _log('pemetaan Biped/Mixamo dipakai:', {k: out[k] for k in need})
        return out
    return None


# ---------------------------------------------------------------- tekstur
def _pil():
    try:
        from PIL import Image
        return Image
    except Exception:
        try:
            subprocess.run([sys.executable, '-m', 'pip', 'install', '--quiet', 'pillow'], check=True, timeout=300)
            from PIL import Image
            return Image
        except Exception as e:
            _log('Pillow tidak tersedia, tekstur dipakai apa adanya (alpha tidak dibuang):', e)
            return None


def _tex_name(d):
    te = ((d.get('m_SavedProperties') or {}).get('m_TexEnvs')) or {}
    for k in BASE_KEYS:
        t = (te.get(k) or {}).get('m_Texture') or {}
        if not t.get('IsNull', True) and t.get('Name'):
            return str(t['Name'])
    return None


def _guess_by_name(mat_name):
    """Tanpa JSON: cari tekstur yang namanya mengandung inti nama material, utamakan akhiran _D/_diffuse/_albedo."""
    core = re.sub(r'^(m|mat|material)[_-]', '', mat_name.lower())
    core = re.sub(r'[_-]?(mat|material)$', '', core)
    best, score = None, 0
    for stem, p in STATE['tex'].items():
        if core and core in stem:
            s = 1 + (3 if re.search(r'(_d|_diffuse|_albedo|_basecolor|_base|_col|_color)$', stem) else 0)
            if s > score:
                best, score = stem, s
    return best


def _opaque_copy(src, dst_dir, mx):
    """Salin tekstur sebagai PNG RGB (alpha dibuang), opsional diperkecil. Kembalikan path hasil."""
    dst_dir.mkdir(parents=True, exist_ok=True)
    Image = _pil()
    if Image is None:
        return src
    try:
        im = Image.open(src)
        im.load()
        w, h = im.size
        if mx and max(w, h) > mx:
            s = mx / max(w, h)
            im = im.resize((max(1, round(w * s)), max(1, round(h * s))), Image.LANCZOS)
        im = im.convert('RGB')
        out = dst_dir / (src.stem + '_rgb.png')
        im.save(out, 'PNG')
        return out
    except Exception as e:
        _log('tekstur tak bisa diproses, dipakai apa adanya:', src.name, e)
        return src


def apply_textures(S, C, soft, list_materials):
    """Pasang peta warna ke semua material model FBX. Dipanggil setelah import/mapping/template, sebelum build."""
    if not STATE['on']:
        return
    mats = list_materials()
    work = pathlib.Path(STATE['dir']).parent / 'fbx_tex'
    mx = int(os.environ.get('LITE_MAX_TEX') or 1024) if (os.environ.get('LITE', '0') or '0') == '1' else 0
    cache, done, missing = {}, 0, []
    _log(f'{len(mats)} material di Studio; atur tekstur (perkecil ke {mx or "asli"})')
    for m in mats:
        name, idx = str(m.get('name', '')).strip(), m.get('index')
        d = STATE['mats'].get(name.lower())
        if d is None:  # nama Studio bisa memotong awalan/akhiran
            d = next((v for k, v in STATE['mats'].items() if k and (k in name.lower() or name.lower() in k)), None)
        stem = None
        if d is not None:
            tn = _tex_name(d)
            stem = tn.lower() if tn else None
        if stem is None or stem not in STATE['tex']:
            stem = _guess_by_name(name)
        if stem is None or stem not in STATE['tex']:
            missing.append(name)
            continue
        flt = ((d or {}).get('m_SavedProperties') or {}).get('m_Floats') or {}
        clip = float(flt.get('_AlphaClip', 0) or 0) > 0
        src = STATE['tex'][stem]
        if stem not in cache:
            cache[stem] = src if clip else _opaque_copy(src, work, mx)
        path = pathlib.Path(cache[stem]).resolve().as_posix()
        soft({'command': 'set', 'settings': {'materials': [{'index': idx, 'base_color': path}]}})
        soft({'command': 'set', 'settings': {'materials': [{'index': idx, 'alpha_mode': 'mask' if clip else 'opaque'}]}})
        _log(f'  material {idx} {name!r} <- {src.name} ({"alpha-clip" if clip else "opaque"})')
        done += 1
    if missing:
        _log('PERINGATAN: tanpa tekstur (akan ditambal putih transparan oleh build_fixing):', missing)
    _log(f'tekstur terpasang: {done}/{len(mats)} material')
