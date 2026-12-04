"""Runner TUNED: runner klukai (hair hard, chest soft, bangs, skirt_fix) dengan nama modul generik.
File BARU; ai_run.py / ai_run_mhgu.py / ai_run_hsin.py tidak diubah."""
"""Runner: kendalikan MHGU Appearance Studio lewat antarmuka AI (protokol v1)."""
import json, os, pathlib, re, shutil, subprocess, sys, time, urllib.parse, urllib.request
import pmx_fix
import skirt_fix_tuned as skirt_fix
import lite_model_tuned as lite_model
import fbx_support

APP = pathlib.Path('app/MHGUAppearanceStudio').resolve()
sys.path.insert(0, str(APP))
import ai_client as C

W = pathlib.Path('work').resolve(); OUT = pathlib.Path('out').resolve()
W.mkdir(exist_ok=True); OUT.mkdir(exist_ok=True)
GENDER = os.environ.get('GENDER', 'f') or 'f'
MODEL_ID = os.environ.get('MODEL_ID', 'f/001') or 'f/001'
SRC = os.environ['MODEL_SRC'].strip()
PMX_OVERLAY_URL = (os.environ.get('PMX_OVERLAY_URL') or '').strip()
SOURCE_YAW = float(os.environ.get('SOURCE_YAW') or 0)
HIDE = [x.strip().lower() for x in (os.environ.get('HIDE_MESHES') or '').split(',') if x.strip()]
S = None


def fetch_model():
    if SRC.lower().startswith('http'):
        suffix = pathlib.Path(urllib.parse.urlparse(SRC).path).suffix.lower() or '.zip'
        dst = W / ('model' + suffix)
        req = urllib.request.Request(SRC, headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://huaxu.app/'})
        with urllib.request.urlopen(req, timeout=300) as r, open(dst, 'wb') as f:
            shutil.copyfileobj(r, f)
        return dst
    return pathlib.Path(SRC).resolve()


def pick_model_entry(path):
    """ZIP berisi beberapa model (mis. PMX di root + FBX di source/): pilih PMX di root, atau MODEL_ENTRY bila diset."""
    import zipfile as _zf
    forced = (os.environ.get('MODEL_ENTRY') or '').strip()
    if forced:
        return forced
    try:
        if not _zf.is_zipfile(path):
            return None
        with _zf.ZipFile(path) as z:
            names = [n for n in z.namelist() if not n.endswith('/')]
        cands = [n for n in names if n.lower().endswith('.pmx') and '/' not in n.replace('\\', '/')]
        if not cands:
            cands = [n for n in names if n.lower().endswith('.pmx')]
        if len(cands) == 1:
            return cands[0]
        if len(cands) > 1:
            return sorted(cands, key=len)[0]
    except Exception as e:
        print('pick_model_entry dilewati:', e, flush=True)
    return None


def start():
    sess = W / 'conn.json'
    proc = subprocess.Popen([str(APP / 'MHGUAppearanceStudio.exe'), '--ai-control', '--ai-session', str(sess)], cwd=str(APP))
    for _ in range(180):
        if sess.exists():
            try:
                s = json.loads(sess.read_text('utf-8-sig'))
                if C.call(s).get('ok'):
                    return proc, s
            except Exception:
                pass
        if proc.poll() is not None:
            raise RuntimeError(f'aplikasi keluar, kode {proc.returncode}')
        time.sleep(1)
    raise RuntimeError('aplikasi tidak siap dalam 3 menit')


def call(cmd, wait=True, timeout=900):
    r = C.call(S, '/v1/command', cmd)
    if r.get('ok') and wait and 'job_id' in (r.get('result') or {}):
        r = C.wait_job(S, r['result']['job_id'], timeout)
    print(cmd['command'], '->', json.dumps(r, ensure_ascii=False)[:700], flush=True)
    if not r.get('ok'):
        raise RuntimeError(cmd['command'] + ' gagal')
    return r


REQ = ['hips', 'spine', 'neck', 'head', 'shoulder_L', 'upper_arm_L', 'forearm_L', 'hand_L', 'thigh_L', 'shin_L', 'foot_L',
       'shoulder_R', 'upper_arm_R', 'forearm_R', 'hand_R', 'thigh_R', 'shin_R', 'foot_R']
SKIP = {'twist', 'roll', 'ik', 'nub', 'end', 'helper', 'dummy', 'tip'}


def find_bones(o):
    if isinstance(o, list) and o and all(isinstance(x, dict) for x in o) \
            and sum('name' in x for x in o) > len(o) // 2 and any('parent' in x for x in o):
        return o
    if isinstance(o, dict):
        for v in o.values():
            r = find_bones(v)
            if r:
                return r
    return None


def find_meshes(o):
    if isinstance(o, dict):
        for k, v in o.items():
            if k in ('meshes', 'parts') and isinstance(v, list) and v:
                return v
            r = find_meshes(v)
            if r:
                return r
    return None


def soft(cmd):
    try:
        call(cmd)
    except Exception as e:
        print('dilewati:', cmd['command'], e, flush=True)


JOINT_MAP_ENV = (os.environ.get('JOINT_MAP') or '').strip()  # JSON {"spine":"上半身2"} nama tulang (override tebakan)
PHYSICS_ENV = (os.environ.get('PHYSICS_SETTINGS') or '').strip()
PHYSICS_PRESET = (os.environ.get('PHYSICS_PRESET') or 'auto').strip()  # auto | soft | medium | hard


def chest_physics():
    """Atur preset fisika (schema: settings.physics.preset), lalu hitung ulang fisika."""
    soft({'command': 'auto_physics'})  # hitung ulang fisika; preset dict ditolak Studio (physics harus array)
    if PHYSICS_ENV:  # JSON bebas, mis. {"physics_tuning": {...}}
        soft({'command': 'set', 'settings': json.loads(PHYSICS_ENV)})


def report_chest():
    for p in (W / 'project').rglob('rig_report.json'):
        d = json.loads(p.read_text('utf-8-sig'))
        for g in d.get('physics', {}).get('parameters', []):
            if g.get('root') in (157, 159):
                print('VERIFIKASI dada root', g['root'], '| preset', g.get('preset'), '| gravity', round(g['gravity']),
                      '| spring', g['spring'], '| damping', round(g['damping'], 2),
                      '| sudut', [round(x, 2) for x in g['angles']], flush=True)


# Fisika rambut & dada aktif secara default (HAIR_PHYSICS=0 untuk rambut statis). Rok/pita/frill/manset tetap statis
# (bobotnya dipindah ke tubuh oleh skirt_fix), jadi kapasitas fisika game (235 node) cukup untuk rambut + dada tanpa dilebur.
HAIR_PHYSICS = (os.environ.get('HAIR_PHYSICS', '1') or '1') != '0'
HAIR_PRESET = (os.environ.get('HAIR_PRESET') or 'hard').strip()  # 'hard' terbukti tidak bergetar (KlukaiC)
CHEST_PRESET = (os.environ.get('CHEST_PRESET') or 'soft').strip()
_BANGS_RAW = (os.environ.get('BANGS_MAX_BONES') or '').strip()
BANGS_MAX = int(_BANGS_RAW) if _BANGS_RAW != '' else 0  # '0' = eksplisit nonaktif
if HAIR_PHYSICS and _BANGS_RAW == '':
    BANGS_MAX = 3  # default (input kosong): poni / helai pendek (<=3 tulang) tetap statis
DISABLE_RE = (os.environ.get('DISABLE_PHYSICS_REGEX') or '').strip()  # mis. Bone_Hair(001|004|007|081)_
# Model ini punya 405 grup fisika / 784 node, kapasitas game hanya 235 -> ~288 grup dimatikan oleh budget,
# sisanya aktif. Poni/rambut belakang/rok jadi campuran ON/OFF (sobek, helai mencuat).
# Solusi: matikan SELURUH keluarga rambut (semua atau tidak sama sekali). Rok TIDAK dimatikan: grup rok yang dimatikan manual malah terlempar ke atas (seperti sayap), sedangkan yang dihandle budget (merge weight) tetap menggantung. STABILIZE_FAMILIES=0 untuk nonaktif.
STABILIZE = (os.environ.get('STABILIZE_FAMILIES', '1') or '1') != '0'
FAMILY_RE = os.environ.get('FAMILY_REGEX') or ('' if HAIR_PHYSICS else r'FHair|SHair|BHair|Hairpin')  # rambut statis hanya jika HAIR_PHYSICS=0
if STABILIZE and not DISABLE_RE:
    DISABLE_RE = FAMILY_RE


TEMPLATE = (os.environ.get('MATERIAL_TEMPLATE') or '').strip()      # '', toon, native
VISUAL_STYLE = (os.environ.get('VISUAL_STYLE') or '').strip()        # '', anime, realistic
COLOR_FACTOR = (os.environ.get('COLOR_FACTOR') or '').strip()        # mis. 0.85
MATERIAL_SETTINGS = (os.environ.get('MATERIAL_SETTINGS') or '').strip()  # JSON [{"match":"..","alpha_mode":"blend"}]
PHYSICS_REGIONS = (os.environ.get('PHYSICS_REGIONS') or '').strip()  # JSON {"裙摆":"soft","头发":"none"}


def try_set(label, variants):
    """Coba beberapa bentuk 'set' sampai Studio menerima salah satunya (nama field belum terdokumentasi).
    Setiap percobaan dicetak ke log; pesan unknown_field dari Studio memuat daftar field yang diizinkan."""
    for st in variants:
        try:
            r = C.call(S, '/v1/command', {'command': 'set', 'settings': st})
        except Exception as e:
            print(label, 'error', e, flush=True)
            continue
        print(label, json.dumps(st, ensure_ascii=False)[:140], '->', json.dumps(r, ensure_ascii=False)[:320], flush=True)
        if r.get('ok'):
            return st
    print(label, ': tidak ada varian yang diterima Studio; cek schema.json di artifact', flush=True)
    return None


def apply_template():
    """MATERIAL_TEMPLATE / VISUAL_STYLE. Dipanggil sebelum pengaturan per-material karena template bisa mereset material."""
    if TEMPLATE:
        try_set('material_template', [{'material_template': TEMPLATE}, {'template': TEMPLATE},
                                      {'materials_template': TEMPLATE}, {'material': {'template': TEMPLATE}}])
    if VISUAL_STYLE:
        try_set('visual_style', [{'visual_style': VISUAL_STYLE}, {'style': VISUAL_STYLE}, {'source_style': VISUAL_STYLE}])


def apply_material_options():
    """COLOR_FACTOR (0-1, semua material) dan MATERIAL_SETTINGS (JSON aturan per nama material)."""
    if not (COLOR_FACTOR or MATERIAL_SETTINGS):
        return
    mats = list_materials()
    print('material terdeteksi:', len(mats), flush=True)
    if COLOR_FACTOR and mats:
        f = float(COLOR_FACTOR)
        first = mats[0].get('index')
        ok = None
        for v in (f, [f, f, f], [f, f, f, 1.0]):
            if try_set('color_factor', [{'materials': [{'index': first, 'color_factor': v}]}]):
                ok = v
                break
        if ok is not None:
            for m in mats[1:]:
                soft({'command': 'set', 'settings': {'materials': [{'index': m.get('index'), 'color_factor': ok}]}})
            print('color_factor diterapkan ke', len(mats), 'material:', ok, flush=True)
    if MATERIAL_SETTINGS:
        try:
            rules = json.loads(MATERIAL_SETTINGS)
        except Exception as e:
            print('MATERIAL_SETTINGS bukan JSON valid:', e, flush=True)
            rules = []
        for rule in rules if isinstance(rules, list) else []:
            key = str(rule.get('match', '')).lower()
            fields = {k: v for k, v in rule.items() if k != 'match'}
            hit = [m for m in mats if key == '*' or (key and key in str(m.get('name', '')).lower())]
            print('aturan material', rule, '->', len(hit), 'material', flush=True)
            for m in hit:
                soft({'command': 'set', 'settings': {'materials': [dict(fields, index=m.get('index'))]}})


TUNING_KEYS = ('clearance', 'softness', 'sway')  # physics_tuning per wilayah (rentang: 0-2, 0.01-1.5, 0.01-1.8)


def parse_spec(spec):
    """'hard@sway=0.5,softness=0.8' -> ('hard', {'sway': 0.5, 'softness': 0.8}); tanpa '@' -> tanpa tuning."""
    preset, _, rest = str(spec).partition('@')
    tun = {}
    for kv in rest.split(','):
        if '=' in kv:
            k, v = kv.split('=', 1)
            k = k.strip().lower()
            try:
                if k in TUNING_KEYS:
                    tun[k] = float(v)
            except ValueError:
                pass
    return preset.strip().lower(), tun


def apply_physics_regions():
    """PHYSICS_REGIONS: JSON {wilayah: preset}. 'none' = matikan grup (terbukti diterima Studio); preset lain dicoba per grup."""
    try:
        cfg = json.loads(PHYSICS_REGIONS) if PHYSICS_REGIONS else {}
    except Exception as e:
        print('PHYSICS_REGIONS bukan JSON valid:', e, flush=True)
        return
    tune = {}  # wilayah -> tuning (sway/clearance/softness); sintaks nilai: 'hard@softness=0.5,sway=0.5'
    for k in list(cfg):
        if '@' in str(cfg[k]):
            p, t = parse_spec(cfg[k])
            cfg[k] = p
            if t:
                tune[k] = t
    # default: dada (胸部) bergoyang; rambut (头发) pakai preset kalau HAIR_PHYSICS aktif. Wilayah yang diisi user tidak ditimpa.
    cfg.setdefault('胸部', CHEST_PRESET)
    if HAIR_PHYSICS:
        cfg.setdefault('头发', HAIR_PRESET)
    st = C.call(S, '/v1/state').get('result') or {}
    ph = ((st.get('project') or {}).get('rig') or {}).get('physics') or []
    # >>> CHEST_REVIVE
    # auto_physics bisa mematikan grup dada (enabled False, mis. FBX Fluorite). Loop di bawah melewati grup mati,
    # jadi preset dan tuning dada tidak pernah terpasang. Nyalakan dulu.
    _cs = str(cfg.get('胸部') or '').split('@')[0].strip().lower()
    if _cs and _cs != 'none':
        _rv = [g['index'] for g in ph if isinstance(g, dict) and 'index' in g and g.get('region') == '胸部' and g.get('enabled') is False]
        if _rv:
            print('chest_revive: grup dada dinyalakan', _rv, 'preset', _cs, flush=True)
            soft({'command': 'set', 'settings': {'physics': [{'index': i, 'enabled': True, 'preset': _cs} for i in _rv]}})
            st = C.call(S, '/v1/state').get('result') or {}
            ph = ((st.get('project') or {}).get('rig') or {}).get('physics') or []
    # <<< CHEST_REVIVE
    # >>> FOOT_OFFSET
    # kunci '_foot_offset' di PHYSICS_REGIONS: naikkan model (offset Y, positif = naik) supaya telapak tidak tenggelam.
    _fo = cfg.get('_foot_offset')
    if _fo not in (None, ''):
        try:
            _adj = dict((st.get('project') or {}).get('adjustment') or {})
            _adj['offset'] = [0.0, float(_fo), 0.0]
            _adj.setdefault('height', 160)
            _adj.setdefault('source_yaw', SOURCE_YAW)
            print('foot_offset: adjustment', _adj, flush=True)
            soft({'command': 'set', 'settings': {'adjustment': _adj}})
        except Exception as e:
            print('foot_offset dilewati:', e, flush=True)
    # <<< FOOT_OFFSET
    # >>> FINGER_CURL
    # kunci '_finger_curl' di PHYSICS_REGIONS (0-80): sudut kepalan jari (setting finger_curl Studio). Kosong = default 45.
    _fc = cfg.get('_finger_curl')
    if _fc not in (None, ''):
        try:
            soft({'command': 'set', 'settings': {'finger_curl': float(_fc)}})
            print('finger_curl:', _fc, flush=True)
        except Exception as e:
            print('finger_curl dilewati:', e, flush=True)
    # <<< FINGER_CURL
    # >>> MAPPING_PROBE
    # probe: kirim key mapping palsu. Studio menolak dan membalas daftar key mapping yang diizinkan (untuk memetakan jari).
    try:
        _pr = C.call(S, '/v1/command', {'command': 'set', 'settings': {'mapping': {'finger_probe_L': '0=probe'}}})
        print('mapping_probe:', json.dumps(_pr, ensure_ascii=False)[:3000], flush=True)
    except Exception as e:
        print('mapping_probe dilewati:', e, flush=True)
    # <<< MAPPING_PROBE
    # >>> PHYSICS_PRESET_PROBE
    # probe: cari bentuk command physics_preset (op, node) dan simpan daftar tulang rig Studio untuk pakaian.
    for _op in ('probe', 'list'):
        try:
            _pp = C.call(S, '/v1/command', {'command': 'physics_preset', 'op': _op})
            print('physics_preset_probe', _op, json.dumps(_pp, ensure_ascii=False)[:2000], flush=True)
        except Exception as e:
            print('physics_preset_probe dilewati', _op, e, flush=True)
    try:
        (OUT / 'rig_bones.json').write_text(json.dumps(C.call(S, '/v1/rig/bones'), ensure_ascii=False)[:3000000], 'utf-8')
    except Exception as e:
        print('rig_bones dilewati:', e, flush=True)
    # <<< PHYSICS_PRESET_PROBE
    # >>> PHYSICS_PRESET_PROBE2
    # probe 2: tunggu preview siap (physics_preset butuh preview hidup), simpan daftar preset lengkap, dan minta Studio menolak op palsu untuk melihat daftar op yang diizinkan.
    import time as _pt
    try:
        _vw = C.call(S, '/v1/command', {'command': 'viewer'})
        print('viewer_open', json.dumps(_vw, ensure_ascii=False)[:800], flush=True)
    except Exception as e:
        print('viewer_open dilewati:', e, flush=True)
    try:
        _rd = None
        for _i in range(60):
            _rd = C.call(S, '/v1/preview/ready')
            _r = (_rd or {}).get('result') if isinstance(_rd, dict) else None
            if isinstance(_r, dict) and _r.get('ready'):
                break
            _pt.sleep(2)
        print('preview_ready', json.dumps(_rd, ensure_ascii=False)[:800], flush=True)
    except Exception as e:
        print('preview_ready dilewati:', e, flush=True)
    try:
        _pl = C.call(S, '/v1/command', {'command': 'physics_preset', 'op': 'list'})
        (OUT / 'physics_presets.json').write_text(json.dumps(_pl, ensure_ascii=False)[:3000000], 'utf-8')
        print('physics_presets.json ditulis', flush=True)
    except Exception as e:
        print('physics_presets dilewati:', e, flush=True)
    try:
        _zz = C.call(S, '/v1/command', {'command': 'physics_preset', 'op': 'zz_probe'})
        print('physics_preset_op_probe', json.dumps(_zz, ensure_ascii=False)[:3000], flush=True)
    except Exception as e:
        print('physics_preset_op_probe dilewati:', e, flush=True)
    # <<< PHYSICS_PRESET_PROBE2
    # >>> PHYSICS_PRESET_PROBE3
    # probe 3: pilih tulang jubah dulu (inspector selected = indeks akar), lalu minta op palsu agar Studio membalas daftar op yang diizinkan. Hasil ditulis ke physics_probe3.json.
    _pr3 = {}
    try:
        _pr3['viewer'] = C.call(S, '/v1/command', {'command': 'viewer'})
    except Exception as e:
        _pr3['viewer_err'] = repr(e)
    for _sel in (0, 1):
        try:
            _pr3['inspector_%d' % _sel] = C.call(S, '/v1/command', {'command': 'inspector', 'settings': {'selected': _sel, 'page': 'node'}})
            _pr3['zz_after_%d' % _sel] = C.call(S, '/v1/command', {'command': 'physics_preset', 'op': 'zz_probe'})
            _pr3['zz_node_%d' % _sel] = C.call(S, '/v1/command', {'command': 'physics_preset', 'op': 'zz_probe', 'node': _sel})
        except Exception as e:
            _pr3['err_%d' % _sel] = repr(e)
    try:
        _pr3['zz_node_36'] = C.call(S, '/v1/command', {'command': 'physics_preset', 'op': 'zz_probe', 'node': 36})
    except Exception as e:
        _pr3['zz_node_36_err'] = repr(e)
    try:
        (OUT / 'physics_probe3.json').write_text(json.dumps(_pr3, ensure_ascii=False)[:3000000], 'utf-8')
    except Exception as e:
        print('physics_probe3 tulis gagal:', e, flush=True)
    for _k, _v in _pr3.items():
        print('probe3', _k, json.dumps(_v, ensure_ascii=False)[:400], flush=True)
    # <<< PHYSICS_PRESET_PROBE3
    # >>> GUIDE_DUMP
    try:
        (OUT / 'guide.json').write_text(json.dumps(C.call(S, '/v1/guide'), ensure_ascii=False, indent=1)[:3000000], 'utf-8')
    except Exception as e:
        print('guide dilewati:', e, flush=True)
    # <<< GUIDE_DUMP
    # >>> SCHEMA_DUMP
    try:
        (OUT / 'schema.json').write_text(json.dumps(C.call(S, '/v1/schema'), ensure_ascii=False, indent=1)[:3000000], 'utf-8')
    except Exception as e:
        print('schema dilewati:', e, flush=True)
    # <<< SCHEMA_DUMP
    off, other = [], {}
    for g in ph:
        if not isinstance(g, dict) or 'index' not in g or g.get('enabled') is False:
            continue
        p = cfg.get(g.get('region'))
        if p is None:
            continue
        if str(p).lower() == 'none':
            off.append(g['index'])
        else:
            other.setdefault(p, []).append(g['index'])
    print(f'physics_regions: {len(off)} grup dimatikan, preset lain: { {k: len(v) for k, v in other.items()} }', flush=True)
    try:  # diagnosis: daftar grup rambut/dada yang masih aktif (ukuran & nama tulang akar)
        ms = C.call(S, '/v1/state?fields=model')
        if not ms.get('ok'):
            ms = C.call(S, '/v1/state')
        nm = {b.get('index', i): str(b.get('name', '')) for i, b in enumerate(find_bones(ms.get('result')) or [])}
        st2 = C.call(S, '/v1/state').get('result') or {}
        for g in (((st2.get('project') or {}).get('rig') or {}).get('physics') or []):
            if isinstance(g, dict) and g.get('region') in ('头发', '胸部'):
                bl = g.get('bones') or []
                print(f"GRUP {g.get('region')} #{g.get('index')}: {'ON ' if g.get('enabled', True) else 'off'} {len(bl)} tulang, preset={g.get('preset')}, akar={nm.get(g.get('root'), g.get('root'))}", flush=True)
    except Exception as e:
        print('log grup gagal:', e, flush=True)
    if off:
        soft({'command': 'set', 'settings': {'physics': [{'index': i, 'enabled': False} for i in off]}})
    for p, ids in other.items():
        soft({'command': 'set', 'settings': {'physics': [{'index': i, 'preset': p} for i in ids]}})
    if tune:
        vals = {r: {**{k: 1.0 for k in TUNING_KEYS}, **t} for r, t in tune.items()}  # nilai tak disebut = 1.0 (netral)
        print('physics_tuning:', vals, flush=True)
        try:
            call({'command': 'set', 'settings': {'physics_tuning': vals}})
        except Exception as e:
            # >>> TUNE_FALLBACK
            # Studio menolak seluruh paket kalau ada clearance (butuh fisika versi baru); ulangi tanpa clearance.
            print('physics_tuning ditolak:', e, '-> ulangi tanpa clearance', flush=True)
            soft({'command': 'set', 'settings': {'physics_tuning': {r_: {k_: v_ for k_, v_ in t_.items() if k_ != 'clearance'} for r_, t_ in vals.items()}}})
            # <<< TUNE_FALLBACK


def disable_short_hair():
    """Matikan fisika poni supaya bentuknya tetap. Dua cara (gabungan/union):
    - BANGS_MAX_BONES: grup 头发 dengan tulang <= N
    - DISABLE_PHYSICS_REGEX: grup yang salah satu nama tulangnya cocok dengan regex
    Dipanggil SETELAH chest_physics() karena auto_physics mengembalikan semua grup jadi aktif."""
    hair_regions = set() if (not STABILIZE or HAIR_PHYSICS) else {'头发'}
    try:
        hair_regions -= set(json.loads(PHYSICS_REGIONS).keys()) if PHYSICS_REGIONS else set()
    except Exception:
        pass
    if BANGS_MAX <= 0 and not DISABLE_RE and not hair_regions:
        return
    st = C.call(S, '/v1/state').get('result') or {}
    ph = ((st.get('project') or {}).get('rig') or {}).get('physics') or []
    names, rx = {}, None
    if DISABLE_RE:
        rx = re.compile(DISABLE_RE)
        ms = C.call(S, '/v1/state?fields=model')
        if not ms.get('ok'):
            ms = C.call(S, '/v1/state')
        bones = find_bones(ms.get('result')) or []
        names = {b.get('index', i): str(b.get('name', '')) for i, b in enumerate(bones)}
    idx = []
    for g in ph:
        if not isinstance(g, dict) or 'index' not in g or g.get('enabled', True) is False:
            continue
        bl = g.get('bones') or []
        by_len = BANGS_MAX > 0 and g.get('region') == '头发' and len(bl) <= BANGS_MAX
        by_name = bool(rx) and any(rx.search(names.get(x, '')) for x in bl)
        by_region = g.get('region') in hair_regions  # semua grup rambut (berlaku untuk model apa pun)
        if by_len or by_name or by_region:
            idx.append(g['index'])
    print(f'fisika dimatikan (bangs_max={BANGS_MAX}, regex={DISABLE_RE!r}, wilayah={sorted(hair_regions)}): {len(idx)} grup', flush=True)
    if idx:
        soft({'command': 'set', 'settings': {'physics': [{'index': i, 'enabled': False} for i in idx]}})


def toks(n):
    return [t.lower() for t in re.findall(r'[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+', n)]


JP_BASE = {'hips': os.environ.get('HIPS_BONE') or '腰', 'spine': '上半身', 'neck': '首', 'head': '頭'}
JP_SIDE = {'shoulder': '肩', 'upper_arm': '腕', 'forearm': 'ひじ', 'hand': '手首',
           'thigh': '足', 'shin': 'ひざ', 'foot': '足首'}


def guess_mapping_jp(items):
    """Pemetaan nama tulang MMD berbahasa Jepang (cocok persis, jadi 左腕捩/左足IK/左足D tidak ikut)."""
    by = {}
    for idx, name, _ in items:
        by.setdefault(name.strip(), idx)
    m = {}
    for k, n in JP_BASE.items():
        if n in by:
            m[k] = by[n]
    for sem, jn in JP_SIDE.items():
        for side, ch in (('L', '左'), ('R', '右')):
            if ch + jn in by:
                m[f'{sem}_{side}'] = by[ch + jn]
    if 'hips' not in m:
        # model JP yang memakai 下半身 (atau センター) sebagai pinggul, bukan 腰
        for alt in ('下半身', 'センター'):
            if alt in by:
                m['hips'] = by[alt]
                break
    return m


def guess_mapping(items):
    jp = guess_mapping_jp(items)
    if all(k in jp for k in REQ):
        return jp
    bp = fbx_support.guess_biped(items)
    if bp and all(k in bp for k in REQ):
        return bp
    out = guess_mapping_latin(items)
    for k, v in jp.items():
        out.setdefault(k, v)
    return out


def guess_mapping_latin(items):
    cand = {}
    for idx, name, _ in items:
        t = toks(name)
        if SKIP & set(t):
            continue
        j = ''.join(t)
        side = 'L' if ({'l', 'left'} & set(t)) else 'R' if ({'r', 'right'} & set(t)) else None
        sem = None
        if 'pelvis' in j or j.endswith('hips') or j == 'hip':
            sem = 'hips'
        elif 'spine' in j and not re.search(r'spine[1-9]', j):
            sem = 'spine'
        elif j.endswith('neck') or re.search(r'neck0?$', j):
            sem = 'neck'
        elif re.search(r'head$', j):
            sem = 'head'
        elif 'clavicle' in j or j.endswith('shoulder'):
            sem = 'shoulder'
        elif j.endswith('forearm') or j.endswith('lowerarm'):
            sem = 'forearm'
        elif j.endswith('upperarm') or j.endswith('uparm') or (j.endswith('arm') and not re.search('fore|lower|hand', j)):
            sem = 'upper_arm'
        elif j.endswith('hand'):
            sem = 'hand'
        elif j.endswith('thigh') or j.endswith('upleg') or j.endswith('upperleg'):
            sem = 'thigh'
        elif j.endswith('calf') or j.endswith('shin') or j.endswith('lowerleg') or (j.endswith('leg') and not re.search('up', j)):
            sem = 'shin'
        elif j.endswith('foot'):
            sem = 'foot'
        if not sem:
            continue
        key = sem if sem in ('hips', 'spine', 'neck', 'head') else (sem + '_' + side if side else None)
        if key:
            cand.setdefault(key, []).append((len(name), idx))
    return {k: min(v)[1] for k, v in cand.items()}


def apply_mapping():
    st = C.call(S, '/v1/state?fields=model')
    if not st.get('ok'):
        st = C.call(S, '/v1/state')
    (OUT / 'model_state.json').write_text(json.dumps(st, ensure_ascii=False)[:3000000], 'utf-8')
    bones = find_bones(st.get('result'))
    if not bones:
        raise RuntimeError('daftar tulang tidak ditemukan di state (lihat model_state.json)')
    items = [(b.get('index', b.get('id', i)), str(b.get('name', '')), b.get('parent')) for i, b in enumerate(bones)]
    (OUT / 'bones.txt').write_text('\n'.join(f'{i}\t{n}\t{p}' for i, n, p in items), 'utf-8')
    names = {i: n for i, n, _ in items}
    mapping = guess_mapping(items)
    if JOINT_MAP_ENV:
        manual = json.loads(JOINT_MAP_ENV)
        by_name = {n: i for i, n, _ in items}
        for k, v in manual.items():
            if v in by_name:
                mapping[k] = by_name[v]
            else:
                print('JOINT_MAP: tulang tidak ditemukan:', v, flush=True)
    print('mapping:', {k: f'{v}={names.get(v)}' for k, v in mapping.items()}, flush=True)
    missing = [k for k in REQ if k not in mapping]
    if missing:
        print('BONES:', ' | '.join(f'{i}:{n}' for i, n, _ in items)[:6000], flush=True)
        raise RuntimeError('joint belum terpetakan: ' + ', '.join(missing))
    call({'command': 'set', 'settings': {'mapping': mapping}})
    soft({'command': 'set', 'settings': {'adjustment': {'height': 160, 'source_yaw': SOURCE_YAW, 'offset': [0, 0, 0]}}})
    meshes = find_meshes(st.get('result')) or []
    names = [(m.get('name') if isinstance(m, dict) else str(m)) for m in meshes]
    (OUT / 'meshes.json').write_text(json.dumps(meshes, ensure_ascii=False)[:500000], 'utf-8')
    print('mesh:', names, flush=True)
    hidden = [n for n in names if n and any(k in n.lower() for k in HIDE)]
    if hidden:
        print('sembunyikan:', hidden, flush=True)
        soft({'command': 'set', 'settings': {'hidden_meshes': hidden}})
    # mat:NAMA di HIDE_MESHES = sembunyikan MATERIAL (bukan mesh). Mesh karakter sering satu saja,
    # jadi HIDE biasa tidak bisa memilih material. Opacity 0 dan used False pada material itu.
    MAT_HIDE = [x.strip()[4:].strip() for x in (os.environ.get('HIDE_MESHES') or '').split(',') if x.strip().lower().startswith('mat:')]
    if MAT_HIDE:
        try:
            _pst = C.call(S, '/v1/state')
            _mats = (((_pst or {}).get('result') or {}).get('project') or {}).get('materials') or []
            # Studio hanya menerima index, opacity (dan field lain dari daftar allowed); kirim minimal.
            _new = []
            for _m in _mats:
                if _m.get('name') in MAT_HIDE and _m.get('index') is not None:
                    _new.append({'index': _m['index'], 'opacity': 0.0})
                    print('materi disembunyikan:', _m.get('name'), 'index', _m['index'], flush=True)
            _rm = C.call(S, '/v1/command', {'command': 'set', 'settings': {'materials': _new}}) if _new else None
            print('set materials ->', json.dumps(_rm, ensure_ascii=False)[:600], flush=True)
        except Exception as e:
            print('sembunyikan materi dilewati:', e, flush=True)


import struct, zlib

MISSING_RE = re.compile(r'请为材质指定颜色图[:：]\s*(.+?)\s*$')
MISSING_OPACITY = float(os.environ.get('MISSING_TEX_OPACITY', '0') or 0)


def make_png(path, rgba=(255, 255, 255, 255), size=4):
    """PNG polos kecil (stdlib saja) sebagai pengganti color map yang hilang."""
    raw = b''.join(b'\x00' + bytes(rgba) * size for _ in range(size))
    def chunk(t, d):
        c = struct.pack('>I', len(d)) + t + d
        return c + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', size, size, 8, 6, 0, 0, 0)) \
        + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')
    pathlib.Path(path).write_bytes(png)


def find_materials(o):
    if isinstance(o, dict):
        v = o.get('materials')
        if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            return v
        for x in o.values():
            r = find_materials(x)
            if r:
                return r
    return None


def material_index(name):
    st = C.call(S, '/v1/state?fields=project')
    if not st.get('ok'):
        st = C.call(S, '/v1/state')
    res = st.get('result') or {}
    mats = find_materials(res.get('project', res)) or []
    (OUT / 'materials.json').write_text(json.dumps(mats, ensure_ascii=False)[:500000], 'utf-8')
    for i, m in enumerate(mats):
        if str(m.get('name', '')).strip() == name:
            return m.get('index', i)
    return None


# >>> TAMBAHAN: penanganan material rambut (alpha test + double-sided) <<<
HAIR_RE = re.compile(r'头发|前发|前髪|hair|poni|fringe|bang|sidelock', re.I)


def list_materials():
    st = C.call(S, '/v1/state?fields=project')
    if not st.get('ok'):
        st = C.call(S, '/v1/state')
    res = st.get('result') or {}
    return find_materials(res.get('project', res)) or []


def fix_hair_materials():
    """Studio hanya menerima field: alpha_mode, base_color, color_factor, control, index, mask, mask_channel,
    opacity, shadow (alpha_test/double_sided/cull/depth_write ditolak, lihat log). Layer overlay '+' -> blend,
    material dasar rambut -> alpha_mode 'mask' (nilai valid: opaque/mask/blend; kalau ditolak, soft() mencatat dan lanjut)."""
    mats = list_materials()
    hair = [m for m in mats if HAIR_RE.search(str(m.get('name', '')))]
    if not hair:
        print('PERINGATAN rambut: tidak ada material rambut terdeteksi', flush=True)
    print('material rambut:', [m.get('name') for m in hair], flush=True)
    for m in hair:
        idx, nm = m.get('index'), str(m.get('name', ''))
        soft({'command': 'set', 'settings': {'materials': [{'index': idx, 'alpha_mode': 'blend' if nm.rstrip().endswith('+') else 'mask'}]}})
    print('fix_hair_materials selesai:', len(hair), 'material', flush=True)


def verify_hair_textures(model_path):
    """Cek tekstur rambut di sekitar model: ada alpha atau tidak."""
    if not model_path:
        return
    root = pathlib.Path(model_path).parent if pathlib.Path(model_path).is_file() else pathlib.Path(model_path)
    exts = {'.png', '.dds', '.tga', '.jpg', '.jpeg', '.bmp', '.webp'}
    hair_tex = [f for f in root.rglob('*') if f.suffix.lower() in exts and HAIR_RE.search(f.name)]
    if not hair_tex:
        print('PERINGATAN rambut: tidak ada file tekstur rambut di', root, flush=True)
        return
    for f in hair_tex:
        has_alpha = None
        try:
            head = f.read_bytes()[:32]
            if f.suffix.lower() == '.dds' and head[:4] == b'DDS ':
                # DDS header: dwFlags di offset 8; DDPF_ALPHAPIXELS = 0x1 di pixel format flags (offset 80)
                if len(head) >= 32:
                    pass  # header pendek; cukup laporkan
                has_alpha = 'cek manual (DDS)'
            elif f.suffix.lower() == '.png' and head[:8] == b'\x89PNG\r\n\x1a\n':
                # color type ada di byte 25 IHDR: 6 = RGBA, 4 = gray+alpha
                ct = head[25] if len(head) > 25 else None
                has_alpha = ct in (4, 6)
        except Exception:
            pass
        print(f'tekstur rambut: {f.name} | alpha: {has_alpha}', flush=True)
# <<< TAMBAHAN


def dump_debug(tag=''):
    """Simpan state Studio ke out/debug/ sebelum build, supaya tetap ada walau build gagal."""
    try:
        dbg = OUT / 'debug'
        dbg.mkdir(parents=True, exist_ok=True)
        for route, name in (('/v1/state', 'state_full.json'), ('/v1/state?fields=model', 'model_state.json'),
                            ('/v1/notes', 'notes.json'), ('/v1/schema', 'schema.json')):
            try:
                r = C.call(S, route)
                (dbg / (tag + name)).write_text(json.dumps(r, ensure_ascii=False, indent=1)[:3000000], 'utf-8')
            except Exception as e:
                print('dump gagal', route, e, flush=True)
        for f in W.rglob('*.json'):
            try:
                shutil.copy2(f, dbg / (tag + f.name))
            except Exception:
                pass
    except Exception as e:
        print('dump_debug gagal:', e, flush=True)


def build_fixing(max_fix=int(os.environ.get('MAX_MISSING_TEX') or 3)):
    """build; kalau ada material tanpa color map, beri PNG pengganti lalu ulangi."""
    fixed = set()
    dump_debug('pre_build_')
    for _ in range(max_fix + 1):
        r = C.call(S, '/v1/command', {'command': 'build'})
        if r.get('ok') and 'job_id' in (r.get('result') or {}):
            r = C.wait_job(S, r['result']['job_id'], 900)
        print('build ->', json.dumps(r, ensure_ascii=False)[:500], flush=True)
        if r.get('ok'):
            return r
        msg = str((r.get('error') or {}).get('message') or ((r.get('job') or {}).get('error') or {}).get('message') or '')
        m = MISSING_RE.search(msg)
        if not m or m.group(1) in fixed:
            raise RuntimeError('build gagal: ' + msg)
        name = m.group(1)
        if len(fixed) >= max_fix:
            raise RuntimeError(
                f'lebih dari {max_fix} material tanpa color map (sudah ditambal: {", ".join(sorted(fixed))}; '
                f'berikutnya: {name}). Kemungkinan besar file tekstur model tidak ikut ter-upload: '
                'zip-kan PMX + folder teksturnya, lalu pakai ZIP itu sebagai model_url.')
        fixed.add(name)
        idx = material_index(name)
        if idx is None:
            raise RuntimeError('material tidak ditemukan di state: ' + name)
        tex = W / f'fallback_{idx}.png'
        make_png(tex)
        item = {'index': idx, 'base_color': tex.as_posix()}
        print(f'material {idx} ({name}) tanpa color map -> pakai PNG pengganti, opacity {MISSING_OPACITY}', flush=True)
        try:
            call({'command': 'set', 'settings': {'materials': [dict(item, alpha_mode='blend', opacity=MISSING_OPACITY)]}})
        except Exception as e:
            print('set opacity ditolak, coba base_color saja:', e, flush=True)
            call({'command': 'set', 'settings': {'materials': [item]}})
        print(json.dumps(C.wait_preview(S, 600), ensure_ascii=False)[:300], flush=True)
    raise RuntimeError('build tidak berhasil setelah penambalan material')


# >>> BASE_STATIC
# Pangkal rantai fisika dikeraskan: rigid body N tulang teratas (per rantai) diubah ke mode 0 (ikut tulang = statis),
# sisanya tetap berfisika. Dipicu lewat kunci khusus di PHYSICS_REGIONS: {"_base_static": "<regex tulang>#<N>"}, mis. "tail_M_#4".
import struct as _st, zipfile as _zf


class _Pmx:
    def __init__(s, b):
        s.b = b; s.p = 4
        assert b[:4] == b'PMX '
        s.ver = s.f('f'); n = s.f('B'); g = list(b[s.p:s.p + n]); s.p += n
        s.enc, s.addv, s.vi, s.ti, s.mi, s.bi, s.mo, s.ri = g[:8]
        for _ in range(4): s.t()

    def f(s, fmt):
        n = _st.calcsize('<' + fmt); v = _st.unpack_from('<' + fmt, s.b, s.p); s.p += n
        return v if len(v) > 1 else v[0]

    def i(s, size, signed=True):
        return s.f({1: 'b', 2: 'h', 4: 'i'}[size] if signed else {1: 'B', 2: 'H', 4: 'I'}[size])

    def t(s):
        n = s.f('i'); d = s.b[s.p:s.p + n]; s.p += n
        return d.decode('utf-16-le' if s.enc == 0 else 'utf-8', errors='replace')

    def parse(s):
        for _ in range(s.f('i')):
            s.p += 12 + 12 + 8 + s.addv * 16
            wt = s.f('B')
            if wt == 0: s.i(s.bi)
            elif wt == 1: s.i(s.bi); s.i(s.bi); s.p += 4
            elif wt in (2, 4):
                for _ in range(4): s.i(s.bi)
                s.p += 16
            elif wt == 3: s.i(s.bi); s.i(s.bi); s.p += 40
            s.p += 4
        nf = s.f('i')
        s.p += nf * s.vi
        for _ in range(s.f('i')): s.t()
        for _ in range(s.f('i')):
            s.t(); s.t(); s.p += 16 + 12 + 4 + 12 + 1 + 16 + 4
            s.i(s.ti); s.i(s.ti); s.p += 1
            sh = s.f('B'); s.i(1 if sh else s.ti); s.t(); s.p += 4
        s.bones = []
        for k in range(s.f('i')):
            name = s.t(); s.t(); s.p += 12; par = s.i(s.bi); s.p += 4; fl = s.f('H')
            if fl & 1: s.i(s.bi)
            else: s.p += 12
            if fl & 0x300: s.i(s.bi); s.p += 4
            if fl & 0x400: s.p += 12
            if fl & 0x800: s.p += 24
            if fl & 0x2000: s.p += 4
            if fl & 0x20:
                s.i(s.bi); s.p += 8
                for _ in range(s.f('i')):
                    s.i(s.bi)
                    if s.f('B'): s.p += 24
            s.bones.append((name, par))
        for _ in range(s.f('i')):
            s.t(); s.t(); s.p += 1; ty = s.f('B')
            for _ in range(s.f('i')):
                if ty in (0, 9): s.i(s.mo); s.p += 4
                elif ty == 1: s.i(s.vi, False); s.p += 12
                elif ty == 2: s.i(s.bi); s.p += 28
                elif ty in (3, 4, 5, 6, 7): s.i(s.vi, False); s.p += 16
                elif ty == 8: s.i(s.mi); s.p += 113
                elif ty == 10: s.i(s.ri); s.p += 25
                else: raise ValueError('morph tipe %d tidak dikenal' % ty)
        for _ in range(s.f('i')):
            s.t(); s.t(); s.p += 1
            for _ in range(s.f('i')):
                ty = s.f('B'); s.i(s.bi if ty == 0 else s.mo)
        s.rbs = []
        for k in range(s.f('i')):
            name = s.t(); s.t(); bone = s.i(s.bi); s.p += 1 + 2 + 1 + 36 + 20
            s.rbs.append({'name': name, 'bone': bone, 'off': s.p, 'mode': s.b[s.p]}); s.p += 1
        return s


def _base_static_spec():
    try:
        v = json.loads(PHYSICS_REGIONS).get('_base_static') if PHYSICS_REGIONS else None
    except Exception:
        return None
    if not v or '#' not in str(v):
        return None
    rx, _, n = str(v).rpartition('#')
    try:
        return re.compile(rx), int(n)
    except Exception:
        return None


def _pmx_static_top(data, rx, n):
    """Kembalikan (data baru, jumlah rigid body yang dijadikan statis)."""
    p = _Pmx(data).parse()
    match = {k for k, r in enumerate(p.rbs) if r['bone'] >= 0 and rx.search(p.bones[r['bone']][0])}
    mbones = {p.rbs[k]['bone'] for k in match}
    out = bytearray(data); cnt = 0
    for k in sorted(match):
        d, b = 0, p.bones[p.rbs[k]['bone']][1]
        while b >= 0:          # kedalaman = jumlah leluhur yang juga rigid body cocok
            if b in mbones: d += 1
            b = p.bones[b][1]
        if d < n and p.rbs[k]['mode'] != 0:
            out[p.rbs[k]['off']] = 0; cnt += 1
            print('  statis:', p.bones[p.rbs[k]['bone']][0], '(kedalaman', d, ')', flush=True)
    return bytes(out), cnt


def patch_base_static(model):
    spec = _base_static_spec()
    if not spec:
        return model
    rx, n = spec
    print(f'base_static: {rx.pattern!r} N={n} pada {model.name}', flush=True)
    try:
        if model.suffix.lower() == '.zip':
            out = model.with_name(model.stem + '_bs.zip'); total = 0
            with _zf.ZipFile(model) as zi, _zf.ZipFile(out, 'w', _zf.ZIP_DEFLATED) as zo:
                for it in zi.infolist():
                    data = zi.read(it)
                    if it.filename.lower().endswith('.pmx'):
                        data, c = _pmx_static_top(data, rx, n); total += c
                    zo.writestr(it, data)
            print('base_static: ', total, 'rigid body dijadikan statis ->', out.name, flush=True)
            return out if total else model
        if model.suffix.lower() == '.pmx':
            data, c = _pmx_static_top(model.read_bytes(), rx, n)
            if c: model.write_bytes(data)
            print('base_static:', c, 'rigid body dijadikan statis', flush=True)
        return model
    except Exception as e:
        print('base_static dilewati:', e, flush=True)
        return model
# <<< BASE_STATIC

SIDE_HAIR_PRESET = (os.environ.get('SIDE_HAIR_PRESET') or '').strip()   # kosong = nonaktif; hard/medium/soft
SIDE_HAIR_RE = (os.environ.get('SIDE_HAIR_RE') or '侧发').strip()        # grup yang tulangnya cocok regex ini


def apply_side_hair():
    """Helai samping (侧发): beri preset SIDE_HAIR_PRESET (kaku tapi tetap bergerak). Grup yang sudah dimatikan tidak dinyalakan lagi."""
    if not SIDE_HAIR_PRESET:
        return
    st = C.call(S, '/v1/state').get('result') or {}
    ph = ((st.get('project') or {}).get('rig') or {}).get('physics') or []
    ms = C.call(S, '/v1/state?fields=model')
    bones = find_bones(ms.get('result')) or []
    names = {b.get('index', i): str(b.get('name', '')) for i, b in enumerate(bones)}
    rx = re.compile(SIDE_HAIR_RE)
    ids = []
    for g in ph:
        if not isinstance(g, dict) or 'index' not in g or g.get('enabled', True) is False:
            continue
        if any(rx.search(names.get(x, '')) for x in (g.get('bones') or [])):
            ids.append(g['index'])
    print(f'side_hair: {len(ids)} grup {SIDE_HAIR_RE!r} diberi preset {SIDE_HAIR_PRESET}', flush=True)
    if ids:
        soft({'command': 'set', 'settings': {'physics': [{'index': i, 'preset': SIDE_HAIR_PRESET} for i in ids]}})


def apply_pmx_overlay(model):
    """PMX_OVERLAY_URL: ganti PMX di dalam zip model dengan file PMX dari URL (teksturnya tetap dari zip).
    Dipakai supaya kamu cukup upload PMX (kecil), bukan zip penuh. Kosong = tidak diubah."""
    url = (os.environ.get('PMX_OVERLAY_URL') or '').strip()
    if not url:
        return model
    if model.suffix.lower() != '.zip':
        print('PMX_OVERLAY_URL diabaikan: model bukan zip', flush=True)
        return model
    import zipfile
    dst_pmx = W / 'overlay.pmx'
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=300) as r, open(dst_pmx, 'wb') as f:
        shutil.copyfileobj(r, f)
    out = W / 'model_overlay.zip'
    with zipfile.ZipFile(model) as zin, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zout:
        pmx_names = [i.filename for i in zin.infolist() if i.filename.lower().endswith('.pmx')]
        if not pmx_names:
            raise RuntimeError('zip model tidak punya PMX untuk di-overlay')
        target = pmx_names[0]
        for info in zin.infolist():
            if info.filename == target:
                zout.writestr(target, dst_pmx.read_bytes())
            else:
                zout.writestr(info, zin.read(info))
    print(f'pmx overlay: {target} diganti dari {url} ({dst_pmx.stat().st_size} byte)', flush=True)
    return out


def apply_pmx_edit(model):
    """PMX_EDIT: edit PMX langsung di runner (tanpa upload). 'poni_lurus' = luruskan chain Fhair_*. Kosong = tidak diubah."""
    mode = (os.environ.get('PMX_EDIT') or '').strip()
    if not mode:
        return model
    if model.suffix.lower() != '.zip':
        print('PMX_EDIT diabaikan: model bukan zip', flush=True)
        return model
    import zipfile, pmx_edit
    fn = {'poni_lurus': pmx_edit.poni_lurus}.get(mode)
    if fn is None:
        raise RuntimeError('PMX_EDIT tidak dikenal: ' + mode)
    out = W / 'model_edit.zip'
    with zipfile.ZipFile(model) as zin, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zout:
        pmx_names = [i.filename for i in zin.infolist() if i.filename.lower().endswith('.pmx')]
        if not pmx_names:
            raise RuntimeError('zip model tidak punya PMX untuk di-edit')
        target = pmx_names[0]
        for info in zin.infolist():
            if info.filename == target:
                new_bytes, n = fn(zin.read(info))
                print(f'pmx edit {mode}: {n} tulang digeser', flush=True)
                zout.writestr(target, new_bytes)
            else:
                zout.writestr(info, zin.read(info))
    return out


def apply_part_presets():
    """PART_PRESETS: JSON list [{"re": "...", "preset": "none|soft|medium|hard"}].
    Urutan = prioritas (grup pertama yang cocok yang dipakai). 'none' = statis (fisika mati).
    Grup yang sudah dimatikan regex lain tidak dinyalakan lagi."""
    raw = (os.environ.get('PART_PRESETS') or '').strip()
    if not raw or raw == '[]':
        return
    entries = json.loads(raw)
    st = C.call(S, '/v1/state').get('result') or {}
    ph = ((st.get('project') or {}).get('rig') or {}).get('physics') or []
    ms = C.call(S, '/v1/state?fields=model')
    bones = find_bones(ms.get('result')) or []
    names = {b.get('index', i): str(b.get('name', '')) for i, b in enumerate(bones)}
    assigned = {}
    for e in entries:
        rx = re.compile(e.get('re') or '$^')
        pr = (e.get('preset') or '').strip()
        for g in ph:
            if not isinstance(g, dict) or 'index' not in g:
                continue
            if g['index'] in assigned or g.get('enabled', True) is False:
                continue
            if any(rx.search(names.get(x, '')) for x in (g.get('bones') or [])):
                assigned[g['index']] = pr
    off = [i for i, p_ in assigned.items() if p_ == 'none']
    on = [{'index': i, 'preset': p_} for i, p_ in assigned.items() if p_ in ('soft', 'medium', 'hard')]
    print(f'part_presets: {len(on)} grup diberi preset, {len(off)} grup statis', flush=True)
    if on:
        soft({'command': 'set', 'settings': {'physics': on}})
    if off:
        soft({'command': 'set', 'settings': {'physics': [{'index': i, 'enabled': False} for i in off]}})


def pick_single_pmx(model):
    """Zip dengan banyak PMX (mis. Chisa 1.02 + 1.03): sisakan satu. MODEL_PMX = bagian nama file (kosong = yang pertama)."""
    want = (os.environ.get('MODEL_PMX') or '').strip()
    if model.suffix.lower() != '.zip':
        return model
    import zipfile
    with zipfile.ZipFile(model) as z:
        pmx = sorted(i.filename for i in z.infolist() if i.filename.lower().endswith('.pmx'))
        if len(pmx) <= 1:
            return model
        pick = next((n for n in pmx if want and want in n), pmx[0])
        print(f'banyak PMX ({len(pmx)}): dipakai {pick}', flush=True)
        out = W / 'model_single.zip'
        with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zout:
            for info in z.infolist():
                if info.filename.lower().endswith('.pmx') and info.filename != pick:
                    continue
                zout.writestr(info, z.read(info))
    return out


def main():
    global S
    rc = 0
    model = fetch_model()
    model = pick_single_pmx(model)
    model = fbx_support.prepare(model, W)  # FBX: pilih satu model, bungkus ulang (PMX tidak berubah)
    HIDE.extend(fbx_support.extra_hide())
    model = apply_pmx_overlay(model)
    model = apply_pmx_edit(model)
    model = lite_model.run(model, W)  # ringankan: buang material dekoratif, tekstur diperkecil (LITE=0 untuk nonaktif)
    model = pmx_fix.fix_model(model, os.environ.get('CHEST_BONE_KEYWORD', 'ChestBone'), W)
    global DISABLE_RE
    if (os.environ.get('SKIRT_FIX', '1') or '1') != '0':
        model, nfix = skirt_fix.fix_model(model, W)
        if nfix:
            # weight rok/lengan sudah dipindah ke tubuh -> fisika tulang-tulang itu tidak dipakai lagi
            DISABLE_RE = (DISABLE_RE + '|' if DISABLE_RE else '') + r'DressA|DressB|DressBelt|Skirt|Pants|Cloth_|Sleeve|Glove|ArmBow|BBow|BackBow|DressBow|Brooch|bone\d{3,5}_(?!Hair|Chest_[LR]|Earring)'
    model = patch_base_static(model)
    print('model:', model, model.stat().st_size, 'byte', flush=True)
    if model.suffix.lower() == '.pmx':
        exts = {'.png', '.jpg', '.jpeg', '.tga', '.bmp', '.dds', '.webp'}
        n = sum(1 for f in model.parent.rglob('*') if f.suffix.lower() in exts)
        print(f'cek tekstur: {n} file gambar di sekitar {model.name}', flush=True)
        if n == 0:
            print('PERINGATAN: tidak ada file tekstur di samping PMX. Pakai ZIP berisi PMX + folder teksturnya.', flush=True)
        verify_hair_textures(model)  # >>> TAMBAHAN
    proc, S = start()
    try:
        for route, name in (('/v1/notes', 'notes.json'), ('/v1/schema', 'schema.json')):
            r = C.call(S, route)
            (OUT / name).write_text(json.dumps(r, ensure_ascii=False, indent=1)[:3000000], 'utf-8')
        print(json.dumps(C.call(S, '/v1/state?detail=summary'), ensure_ascii=False)[:800], flush=True)
        res = C.call(S, f'/v1/armors?gender={GENDER}&search={MODEL_ID}&limit=50').get('result') or {}
        rows = res.get('rows', []) if isinstance(res, dict) else res
        pick = next((x for x in rows if x.get('model_id') == MODEL_ID), rows[0] if rows else None)
        if not pick:
            raise RuntimeError('armor tidak ditemukan: ' + MODEL_ID)
        print('armor:', pick, flush=True)
        _entry = pick_model_entry(model)
        _imp = {'command': 'import', 'source': model.as_posix(), 'destination': (W / 'project').as_posix()}
        if _entry:
            _imp['model_entry'] = _entry
            print('model_entry:', _entry, flush=True)
        call(_imp)
        print(json.dumps(C.wait_preview(S, 600), ensure_ascii=False)[:500], flush=True)
        (OUT / 'state_full.json').write_text(json.dumps(C.call(S, '/v1/state'), ensure_ascii=False, indent=1)[:3000000], 'utf-8')
        call({'command': 'set', 'settings': {'target': {'gender': GENDER, 'series_index': pick['series_index']}}})
        call({'command': 'auto_fit'})
        apply_mapping()
        apply_template()
        fbx_support.apply_textures(S, C, soft, list_materials)
        fix_hair_materials()  # >>> TAMBAHAN
        apply_material_options()
        chest_physics()
        disable_short_hair()
        apply_physics_regions()
        apply_side_hair()
        apply_part_presets()
        print(json.dumps(C.wait_preview(S, 600), ensure_ascii=False)[:600], flush=True)
        build_fixing()
        report_chest()
        call({'command': 'export', 'path': (OUT / 'MHGU_mod.zip').as_posix()})
        try:
            call({'command': 'capture', 'path': (OUT / 'preview.png').as_posix(), 'area': 'window'}, wait=False)
        except Exception as e:
            print('capture dilewati:', e)
    except Exception as e:
        rc = 1
        print('ERROR:', e, flush=True)
        try:
            st = C.call(S, '/v1/state').get('result', {})
            print('workflow:', st.get('workflow'), '| preview:', st.get('preview'), flush=True)
            call({'command': 'capture', 'path': (OUT / 'error.png').as_posix(), 'area': 'window'}, wait=False)
        except Exception:
            pass
    finally:
        proc.terminate()
        for p in (W / 'project').rglob('*'):
            if p.is_file() and p.name in ('import.log', 'rig_report.json'):
                shutil.copy(p, OUT / ('log_' + p.name))
    return rc


if __name__ == '__main__':
    sys.exit(main())
