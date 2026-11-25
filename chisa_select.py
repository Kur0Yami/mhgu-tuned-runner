"""Pilih satu PMX dari Chisa.zip (1.02 atau 1.03) supaya runner memakai PMX yang benar."""
import sys, zipfile
src, dst, ver = sys.argv[1], sys.argv[2], sys.argv[3]
with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, 'w') as zout:
    pmx = [i.filename for i in zin.infolist() if i.filename.lower().endswith('.pmx')]
    keep = [n for n in pmx if ver in n] or pmx[:1]
    print('PMX dipakai:', keep, flush=True)
    for info in zin.infolist():
        if info.filename in pmx and info.filename not in keep:
            continue
        zout.writestr(info, zin.read(info))
