"""
convert_ue.py — .uemodel (UEFormat) -> .glb / .fbx lewat Blender headless.

Dipanggil dari workflow:
  blender -b --python scripts/convert_ue.py -- <in_dir> <out_dir> <addon_parent_dir> <export_fbx:0|1>

addon_parent_dir = folder yang berisi folder io_scene_ueformat
                   (di repo UEFormat: plugins/blender)
"""
import bpy, sys, os, re

argv = sys.argv[sys.argv.index("--") + 1:]
IN_DIR, OUT_DIR, ADDON_PARENT = argv[0], argv[1], argv[2]
EXPORT_FBX = len(argv) > 3 and argv[3] == "1"
os.makedirs(OUT_DIR, exist_ok=True)

# ---- reset scene + register addon UEFormat langsung dari source ----
bpy.ops.wm.read_factory_settings(use_empty=True)
sys.path.insert(0, ADDON_PARENT)
import io_scene_ueformat  # butuh modul 'zstandard' di python Blender
io_scene_ueformat.register()
print("[convert] UEFormat addon registered")

# ---- index file ----
models, textures = [], {}
for root, _, files in os.walk(IN_DIR):
    for f in files:
        p = os.path.join(root, f)
        low = f.lower()
        if low.endswith(".uemodel"):
            models.append(p)
        m = re.search(r"_(down|up|face|hair|body|cloth|hat)_([a-z]+)\.(png|tga|jpg|jpeg)$", low)
        if m:
            textures[(m.group(1), m.group(2))] = p
print("[convert] models:", models)
print("[convert] textures:", sorted(textures))

PARTS = ("down", "up", "face", "hair", "body", "cloth", "hat")

def part_of(name):
    n = name.lower()
    toks = re.split(r"[_\s.\-]+", n)
    for p in PARTS:
        if p in toks:
            return p
    for p in PARTS:
        if p in n:
            return p
    return None

def load_img(path, colorspace):
    img = bpy.data.images.load(path, check_existing=True)
    img.colorspace_settings.name = colorspace
    return img

def hookup_materials():
    for mat in bpy.data.materials:
        part = part_of(mat.name)
        d = textures.get((part, "d")) if part else None
        n = textures.get((part, "n")) if part else None
        print(f"[convert] material '{mat.name}' -> part={part} D={bool(d)} N={bool(n)}")
        if not d and not n:
            continue
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF") or nt.nodes.new("ShaderNodeBsdfPrincipled")
        if d:
            t = nt.nodes.new("ShaderNodeTexImage")
            t.image = load_img(d, "sRGB")
            nt.links.new(t.outputs["Color"], bsdf.inputs["Base Color"])
        if n:
            t = nt.nodes.new("ShaderNodeTexImage")
            t.image = load_img(n, "Non-Color")
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nt.links.new(t.outputs["Color"], nm.inputs["Color"])
            nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])

def clear_scene():
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    for coll in (bpy.data.meshes, bpy.data.armatures, bpy.data.materials, bpy.data.images):
        for b in list(coll):
            coll.remove(b)

if not models:
    sys.exit("[convert] ERROR: tidak ada .uemodel di " + IN_DIR)

for mp in models:
    stem = os.path.splitext(os.path.basename(mp))[0]
    print(f"[convert] === import {stem} ===")
    res = bpy.ops.uf.import_uemodel(
        filepath=mp,
        directory=os.path.dirname(mp) + os.sep,
        files=[{"name": os.path.basename(mp)}],
    )
    print("[convert] import result:", res)
    print("[convert] objects:", [(o.name, o.type) for o in bpy.data.objects])

    hookup_materials()

    glb = os.path.join(OUT_DIR, stem + ".glb")
    bpy.ops.export_scene.gltf(filepath=glb, export_format="GLB", use_selection=False)
    print("[convert] wrote", glb)

    if EXPORT_FBX:
        fbx = os.path.join(OUT_DIR, stem + ".fbx")
        bpy.ops.export_scene.fbx(
            filepath=fbx, use_selection=False, add_leaf_bones=False,
            object_types={"ARMATURE", "MESH"}, path_mode="COPY", embed_textures=True,
        )
        print("[convert] wrote", fbx)

    clear_scene()

print("[convert] DONE")
