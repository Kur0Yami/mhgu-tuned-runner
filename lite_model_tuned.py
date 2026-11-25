"""Versi Python dari pmx_lite_pusher.html: buang material dekoratif, vertex yang tak terpakai, sphere/toon map,
dan perkecil tekstur -> ZIP 'lite' yang lebih ringan untuk emulator. Dipanggil otomatis dari ai_run.py.

Env: LITE (1/0), LITE_MAX_TEX (512/1024/2048), LITE_REMOVE_REGEX, LITE_COMPACT (1/0), LITE_DROP_SPHERE (1/0)
"""
import io, os, re, struct, subprocess, sys, zipfile, pathlib

DEFAULT_REMOVE = r'\+\s*$|eye_?hi|star|heart|^emo(tion)?\d*$|声痕|^weapon'  # senjata & stiker emosi tidak perlu di armor


def norm_key(s):
    s = re.sub(r'#U([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), s)
    return s.replace('\\', '/').lstrip('./').lower() if s.startswith('./') else s.replace('\\', '/').lower()


def sanitize(n, idx):
    base = re.split(r'[\\/]', n)[-1]
    m = re.search(r'\.[A-Za-z0-9]+$', base)
    ext = m.group(0).lower() if m else ''
    stem = re.sub(r'[^A-Za-z0-9._-]+', '_', base[:len(base) - len(ext)])
    if not re.search(r'[A-Za-z0-9]', stem): stem = f'tex{idx}'
    return stem + ext


class PMX:
    pass


def parse(u8):
    if u8[:4] != b'PMX ': raise ValueError('Bukan file PMX')
    p = PMX(); p.u8 = u8
    p.ver = struct.unpack_from('<f', u8, 4)[0]
    gn = u8[8]; g = list(u8[9:9 + gn])
    p.enc, p.addUV, p.vi, p.ti, p.mi, p.bi, p.moi, p.ri = g[:8]
    o = 9 + gn
    dec = 'utf-16-le' if p.enc == 0 else 'utf-8'
    def i32():
        nonlocal o; v = struct.unpack_from('<i', u8, o)[0]; o += 4; return v
    def txt():
        nonlocal o; l = i32(); s = u8[o:o + l]; o += l; return s.decode(dec, 'replace')
    def sidx(sz):
        nonlocal o
        v = struct.unpack_from({1: '<b', 2: '<h', 4: '<i'}[sz], u8, o)[0]; o += sz; return v
    def vidx(sz):
        nonlocal o
        v = struct.unpack_from({1: '<B', 2: '<H', 4: '<i'}[sz], u8, o)[0]; o += sz; return v
    for _ in range(4): l = i32(); o += l
    p.head = u8[:o]
    nv = i32(); p.nv = nv; voff = []
    for _ in range(nv):
        voff.append(o); o += 32 + 16 * p.addUV; wt = u8[o]; o += 1
        if wt == 0: o += p.bi
        elif wt == 1: o += 2 * p.bi + 4
        elif wt in (2, 4): o += 4 * p.bi + 16
        elif wt == 3: o += 2 * p.bi + 4 + 36
        else: raise ValueError(f'tipe weight {wt}')
        o += 4
    voff.append(o); p.voff = voff
    nf = i32()
    fmt = {1: 'B', 2: 'H', 4: 'i'}[p.vi]
    import array
    arr = array.array(fmt); arr.frombytes(bytes(u8[o:o + nf * p.vi])); o += nf * p.vi
    p.faces = arr
    nt = i32(); p.texs = [txt() for _ in range(nt)]
    nm = i32(); p.mats = []
    for _ in range(nm):
        ms = o; name = txt(); txt(); o += 65; a_end = o
        tex = sidx(p.ti); sph = sidx(p.ti); smode = u8[o]; tflag = u8[o + 1]; o += 2
        toon = sidx(p.ti) if tflag == 0 else u8[o]
        if tflag != 0: o += 1
        ms2 = o; ml = i32(); o += ml; memo = u8[ms2:o]; cnt = i32()
        p.mats.append(dict(name=name, a=u8[ms:a_end], tex=tex, sph=sph, smode=smode, tflag=tflag, toon=toon, memo=memo, cnt=cnt))
    bs = o; nb = i32()
    for _ in range(nb):
        txt(); txt(); o += 12; sidx(p.bi); o += 4
        fl = struct.unpack_from('<H', u8, o)[0]; o += 2
        if fl & 1: sidx(p.bi)
        else: o += 12
        if fl & 0x300: sidx(p.bi); o += 4
        if fl & 0x400: o += 12
        if fl & 0x800: o += 24
        if fl & 0x2000: o += 4
        if fl & 0x20:
            sidx(p.bi); o += 8
            for _ in range(i32()):
                sidx(p.bi); f = u8[o]; o += 1
                if f: o += 24
    p.bones = u8[bs:o]
    nmo = i32(); p.morphs = []
    for _ in range(nmo):
        hs = o; txt(); txt(); o += 1; typ = u8[o]; o += 1; cs = o; n = i32()
        header = u8[hs:cs]; offs = []
        for _ in range(n):
            st = o; kind = 'o'; idx = 0; isz = 0
            if typ in (0, 9): sidx(p.moi); o += 4
            elif typ == 1: kind = 'v'; isz = p.vi; idx = vidx(p.vi); o += 12
            elif typ == 2: sidx(p.bi); o += 28
            elif 3 <= typ <= 7: kind = 'v'; isz = p.vi; idx = vidx(p.vi); o += 16
            elif typ == 8: kind = 'm'; isz = p.mi; idx = sidx(p.mi); o += 113
            elif typ == 10: sidx(p.ri); o += 25
            else: raise ValueError(f'tipe morph {typ}')
            offs.append((kind, idx, isz, u8[st:o]))
        p.morphs.append((header, typ, offs))
    p.tail = u8[o:]
    return p


def diffuse_alpha(m):
    a = bytes(m['a']); o = 0
    for _ in range(2):
        o += 4 + struct.unpack_from('<i', a, o)[0]
    return struct.unpack_from('<4f', a, o)[3]


def wi(sz, v, unsigned=False):
    return struct.pack({1: '<B' if unsigned else '<b', 2: '<H' if unsigned else '<h', 4: '<i'}[sz], v)


def build(p, remove, compact, drop_sph, resolver):
    keep = []; new_faces = []; map_mat = [-1] * len(p.mats); off = 0
    for i, m in enumerate(p.mats):
        st = off; off += m['cnt']
        if off > len(p.faces): raise ValueError('face material melebihi total')
        if i in remove: continue
        map_mat[i] = len(keep); keep.append(i); new_faces.extend(p.faces[st:off])
    used = bytearray(p.nv)
    for f in new_faces: used[f] = 1
    map_v = [0] * p.nv; n2 = 0
    for i in range(p.nv):
        if compact: 
            if used[i]: map_v[i] = n2; n2 += 1
            else: map_v[i] = -1
        else: map_v[i] = n2; n2 += 1
    tex_names = []; tex_idx = {}
    def new_tex(old):
        if old < 0: return -1
        nm = resolver(old)
        if nm is None: return -1
        if nm not in tex_idx: tex_idx[nm] = len(tex_names); tex_names.append(nm)
        return tex_idx[nm]
    mat_tex = []
    for i in keep:
        m = p.mats[i]
        t = new_tex(m['tex']); s = -1 if drop_sph else new_tex(m['sph'])
        tn = 0 if drop_sph else (new_tex(m['toon']) if m['tflag'] == 0 else m['toon'])
        mat_tex.append((t, s, tn))
    enc = 'utf-16-le' if p.enc == 0 else 'utf-8'
    def text(s):
        b = s.encode(enc); return struct.pack('<i', len(b)) + b
    out = [bytes(p.head), struct.pack('<i', n2)]
    for i in range(p.nv):
        if map_v[i] >= 0: out.append(bytes(p.u8[p.voff[i]:p.voff[i + 1]]))
    out.append(struct.pack('<i', len(new_faces)))
    import array
    fa = array.array({1: 'B', 2: 'H', 4: 'i'}[p.vi], [map_v[f] for f in new_faces]); out.append(fa.tobytes())
    out.append(struct.pack('<i', len(tex_names)))
    for t in tex_names: out.append(text(t))
    out.append(struct.pack('<i', len(keep)))
    for k, i in enumerate(keep):
        m = p.mats[i]; t, s, tn = mat_tex[k]
        out.append(bytes(m['a'])); out.append(wi(p.ti, t)); out.append(wi(p.ti, s))
        out.append(bytes([0 if drop_sph else m['smode'], 1 if drop_sph else m['tflag']]))
        if not drop_sph and m['tflag'] == 0: out.append(wi(p.ti, tn))
        else: out.append(bytes([tn & 255]))
        out.append(bytes(m['memo'])); out.append(struct.pack('<i', m['cnt']))
    out.append(bytes(p.bones)); out.append(struct.pack('<i', len(p.morphs)))
    dropped = 0
    for header, typ, offs in p.morphs:
        outs = []
        for kind, idx, isz, raw in offs:
            if kind == 'v':
                v2 = map_v[idx]
                if v2 < 0: dropped += 1; continue
                outs.append(wi(p.vi, v2, True) + bytes(raw[isz:]))
            elif kind == 'm':
                if idx < 0: outs.append(bytes(raw)); continue
                m2 = map_mat[idx]
                if m2 < 0: dropped += 1; continue
                outs.append(wi(p.mi, m2) + bytes(raw[isz:]))
            else: outs.append(bytes(raw))
        out.append(bytes(header)); out.append(struct.pack('<i', len(outs))); out.extend(outs)
    out.append(bytes(p.tail))
    stats = dict(v0=p.nv, v1=n2, t0=len(p.faces) // 3, t1=len(new_faces) // 3, m0=len(p.mats), m1=len(keep), tx0=len(p.texs), tx1=len(tex_names), dropped=dropped)
    return b''.join(out), tex_names, stats


def _pil():
    try:
        from PIL import Image; return Image
    except Exception:
        try:
            subprocess.run([sys.executable, '-m', 'pip', 'install', '--quiet', 'pillow'], check=True, timeout=300)
            from PIL import Image; return Image
        except Exception as e:
            print('PERINGATAN lite: Pillow tidak tersedia, tekstur tidak diperkecil:', e, flush=True); return None


def shrink(raw, ext, mx, Image):
    if Image is None or ext not in ('png', 'jpg', 'jpeg', 'bmp', 'webp', 'tga'): return raw, ext, 'disalin'
    try:
        im = Image.open(io.BytesIO(raw)); im.load()
    except Exception:
        return raw, ext, 'tak bisa dibaca, disalin'
    w, h = im.size
    if max(w, h) <= mx and ext != 'tga': return raw, ext, f'{w}x{h} tetap'
    if max(w, h) > mx:
        s = mx / max(w, h); im = im.resize((max(1, round(w * s)), max(1, round(h * s))), Image.LANCZOS)
    if im.mode not in ('RGB', 'RGBA', 'L', 'LA'): im = im.convert('RGBA')
    b = io.BytesIO(); im.save(b, 'PNG', optimize=False)
    return b.getvalue(), 'png', f'{w}x{h} -> {im.size[0]}x{im.size[1]}'


def run(model, workdir, log=print):
    """model: path ZIP berisi PMX. Mengembalikan path ZIP lite (atau model asli jika dilewati/gagal)."""
    model = pathlib.Path(model)
    if (os.environ.get('LITE', '1') or '1') == '0': return model
    if model.suffix.lower() != '.zip':
        log('lite: model bukan ZIP, dilewati'); return model
    try:
        mx = int(os.environ.get('LITE_MAX_TEX') or 1024)
        rx = re.compile(os.environ.get('LITE_REMOVE_REGEX') or DEFAULT_REMOVE, re.I)
        compact = (os.environ.get('LITE_COMPACT', '1') or '1') != '0'
        drop = (os.environ.get('LITE_DROP_SPHERE', '1') or '1') != '0'
        z = zipfile.ZipFile(model); entries = {}
        pmx_info = None
        for i in z.infolist():
            if i.is_dir(): continue
            entries[norm_key(i.filename)] = i
            if i.filename.lower().endswith('.pmx') and (pmx_info is None or i.file_size > pmx_info.file_size): pmx_info = i
        if not pmx_info: log('lite: tidak ada PMX di ZIP, dilewati'); return model
        p = parse(z.read(pmx_info))
        remove = {i for i, m in enumerate(p.mats) if rx.search(m['name'])}
        # Material dengan diffuse alpha 0 = tersembunyi secara default di MMD (varian kostum P2/P3, NoShoes/Hide, dst.
        # yang dinyalakan lewat morph). Studio tidak memakai morph, jadi semuanya tampil bertumpuk (kaki/mata kaki "ketarik").
        if (os.environ.get('LITE_DROP_HIDDEN', '1') or '1') != '0':
            hidden = {i for i, m in enumerate(p.mats) if diffuse_alpha(m) <= 0.0 and i not in remove}
            if hidden: log(f'lite: buang {len(hidden)} material tersembunyi (diffuse alpha 0): {[p.mats[i]["name"] for i in sorted(hidden)]}')
            remove |= hidden
        log(f'lite: {p.nv} vertex, {len(p.faces)//3} segitiga, {len(p.mats)} material, {len(p.texs)} tekstur; buang material: {[p.mats[i]["name"] for i in sorted(remove)]}')
        used = set()
        for i, m in enumerate(p.mats):
            if i in remove: continue
            if m['tex'] >= 0: used.add(m['tex'])
            if not drop:
                if m['sph'] >= 0: used.add(m['sph'])
                if m['tflag'] == 0 and m['toon'] >= 0: used.add(m['toon'])
        Image = _pil(); plan = {}; by_entry = {}; names = set(); files = []
        def find(name):
            k = norm_key(name)
            if k in entries: return entries[k]
            base = k.split('/')[-1]; hit = [e for kk, e in entries.items() if kk.split('/')[-1] == base]
            return hit[0] if len(hit) == 1 else None
        for idx in sorted(used):
            orig = p.texs[idx]; e = find(orig)
            if e is None:
                plan[idx] = 'tex/' + sanitize(orig, idx); log('lite PERINGATAN: tekstur tidak ada di ZIP:', orig); continue
            if e.filename in by_entry: plan[idx] = by_entry[e.filename]; continue
            raw = z.read(e); nm = sanitize(orig, idx); ext = nm.rsplit('.', 1)[-1].lower() if '.' in nm else ''
            data, ext2, note = shrink(raw, ext, mx, Image)
            nm = re.sub(r'\.[A-Za-z0-9]+$', '', nm) + '.' + ext2; full = 'tex/' + nm; c = 2
            while full.lower() in names: full = 'tex/' + re.sub(r'(\.[^.]+)$', f'_{c}\\1', nm); c += 1
            names.add(full.lower()); by_entry[e.filename] = full; plan[idx] = full; files.append((full, data))
            log(f'  {full}: {note} ({len(raw)//1024} KB -> {len(data)//1024} KB)')
        pmx_bytes, _, st = build(p, remove, compact, drop, lambda i: plan.get(i))
        pathlib.Path(workdir).mkdir(parents=True, exist_ok=True)
        out = pathlib.Path(workdir) / (model.stem + '_lite.zip')
        stem = pathlib.Path(pmx_info.filename).stem
        with zipfile.ZipFile(out, 'w') as oz:
            oz.writestr(stem + '.pmx', pmx_bytes, compress_type=zipfile.ZIP_DEFLATED)
            for name, data in files:
                oz.writestr(name, data, compress_type=zipfile.ZIP_STORED if name.lower().endswith(('.png', '.jpg', '.jpeg')) else zipfile.ZIP_DEFLATED)
        log(f"lite: segitiga {st['t0']}->{st['t1']}, vertex {st['v0']}->{st['v1']}, material {st['m0']}->{st['m1']}, tekstur {st['tx0']}->{st['tx1']}, ZIP {model.stat().st_size//1048576} MB -> {out.stat().st_size//1048576} MB")
        return out
    except Exception as e:
        import traceback; traceback.print_exc()
        log('PERINGATAN lite gagal, model dipakai apa adanya:', repr(e)); return model
