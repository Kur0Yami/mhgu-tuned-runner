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


# ---------------------------------------------------------------- tekuk jari FBX (sebelum Studio membaca)
FINGER_DIGITS = (1, 2, 3, 4)  # index, middle, ring, pinky (ibu jari Finger0 tidak disentuh)


def _finger_curl_from_env():
    """Nilai _finger_curl (0-80) dari PHYSICS_REGIONS. Kosong/0 = tidak ada tekukan."""
    import json as _j
    try:
        v = (_j.loads(os.environ.get('PHYSICS_REGIONS') or '{}') or {}).get('_finger_curl')
        return max(0.0, min(80.0, float(v))) if v not in (None, '') else 0.0
    except Exception:
        return 0.0


def bend_fingers(fbx_path, curl=None):
    """Putar Lcl Rotation tulang jari Bip001_{L,R}_Finger{1-4}{,1,2} di sumbu lokal Z (ke arah telapak).
    Sudut: pangkal 0.5*curl, sendi tengah 0.8*curl, ujung 0.5*curl. Mengubah file FBX di tempat (tipe double, ukuran tetap).
    Mengembalikan jumlah tulang yang diubah. Tanpa curl = tidak menyentuh file."""
    import struct, math
    if curl is None:
        curl = _finger_curl_from_env()
    if not curl or curl <= 0:
        return 0
    path = pathlib.Path(fbx_path)
    d = bytearray(path.read_bytes())
    if not d.startswith(b'Kaydara FBX Binary  '):
        return 0
    ver = struct.unpack_from('<I', d, 23)[0]
    if ver >= 7500:  # format node 64-bit belum didukung di sini; biarkan file apa adanya
        _log('tekuk jari dilewati: FBX versi', ver, '(butuh format 7400)')
        return 0

    def rd(p, fmt):  # baca satu nilai little-endian
        v = struct.unpack_from('<' + fmt, d, p)[0]
        return v, p + struct.calcsize('<' + fmt)

    def prop(p):
        t = chr(d[p]); p += 1
        if t == 'Y': return rd(p, 'h')
        if t == 'C': return d[p] != 0, p + 1
        if t == 'I': return rd(p, 'i')
        if t == 'F': return rd(p, 'f')
        if t == 'D': return rd(p, 'd')
        if t == 'L': return rd(p, 'q')
        if t in 'fdli':
            n, enc, cl = struct.unpack_from('<III', d, p); p += 12 + cl
            return None, p
        if t in 'SR':
            n, = struct.unpack_from('<I', d, p); p += 4
            v = bytes(d[p:p + n]); p += n
            return v, p
        raise ValueError('prop ' + t)

    rot_slots = []  # (model_name, [off_x, off_y, off_z], [x, y, z])

    # rekam offset nilai (properti P: nama, tipe, label, flag, x, y, z)
    def node2(p):
        end, npr, plen = struct.unpack_from('<III', d, p)
        nl = d[p + 12]
        name = d[p + 13:p + 13 + nl].decode('utf-8', 'replace')
        q = p + 13 + nl
        if end == 0:
            return None, q
        vals, voffs = [], []
        for _ in range(npr):
            st = q
            v, q = prop(q)
            vals.append(v)
            voffs.append(st)
        kids = []
        while q < end:
            c, q = node2(q)
            if c is None:
                break
            kids.append(c)
        return {'name': name, 'vals': vals, 'voffs': voffs, 'kids': kids}, end

    top = []
    p = 27
    while p < len(d) - 25:
        n, p2 = node2(p)
        if n is None:
            break
        top.append(n)
        p = p2

    def walk(nodes, out):
        for n in nodes:
            out.append(n)
            walk(n['kids'], out)
        return out

    targets = {}
    for n in walk(top, []):
        if n['name'] != 'Model' or len(n['vals']) < 2 or not isinstance(n['vals'][1], bytes):
            continue
        mname = n['vals'][1].split(b'\x00\x01')[0].decode('utf-8', 'replace')
        for side in ('L', 'R'):
            for dg in FINGER_DIGITS:
                for suffix, frac in (('', 0.5), ('1', 0.8), ('2', 0.5)):
                    if mname == f'Bip001_{side}_Finger{dg}{suffix}':
                        targets[mname] = (n, frac)
    changed = 0
    for mname, (n, frac) in targets.items():
        props70 = [k for k in n['kids'] if k['name'] == 'Properties70']
        if not props70:
            continue
        for pn in props70[0]['kids']:
            if pn['name'] != 'P' or not pn['vals'] or pn['vals'][0] != b'Lcl Rotation':
                continue
            xs = pn['vals'][4:7]
            offs = pn['voffs'][4:7]
            if any(not isinstance(x, float) for x in xs):
                continue
            a, b, c = [math.radians(x) for x in xs]
            R0 = _mm(_mm(_rz(c), _ry(b)), _rx(a))
            R1 = _mm(R0, _rz(math.radians(curl * frac)))
            ny = math.degrees(math.asin(max(-1.0, min(1.0, -R1[2][0]))))
            nx = math.degrees(math.atan2(R1[2][1], R1[2][2]))
            nz = math.degrees(math.atan2(R1[1][0], R1[0][0]))
            # offset = posisi byte tipe ('D'), nilai double ada 1 byte setelahnya
            for off, val in zip(offs, (nx, ny, nz)):
                struct.pack_into('<d', d, off + 1, val)
            changed += 1
    if changed:
        path.write_bytes(bytes(d))
        _log(f'tekuk jari FBX: {changed} tulang, curl={curl:g} (pangkal {0.5*curl:g}, tengah {0.8*curl:g}, ujung {0.5*curl:g} derajat)')
    return changed


def _finish(root, pick, W):
    pick_path = (root / pick)
    try:
        fix_binary_fbx(pick_path)
    except Exception as e:
        _log('tambal FBX dilewati:', repr(e))
    try:
        bend_fingers(pick_path)  # no-op kalau _finger_curl kosong/0
    except Exception as e:
        _log('tekuk jari dilewati:', repr(e))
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
