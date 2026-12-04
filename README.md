# MHGU Appearance Runner (repo baru)

Kode inti pipeline MHGU Appearance Studio. Model (zip) masih di repo lama:
https://github.com/Kur0Yami/mhgu-appearance-runner/tree/main/models

## Isi
- `ai_run_tuned.py`: runner utama (fisika per grup, preset, edit PMX, overlay PMX, debug dump)
- `pmx_edit.py`: edit PMX langsung di runner (`poni_lurus`)
- `fbx_support.py`: dukungan FBX langsung (pilih satu FBX, pemetaan Biped/Mixamo, tekstur otomatis dari `Materials/*.json`)
- `lite_model_tuned.py`, `skirt_fix_tuned.py`: modul pendukung
- `.github/workflows/mhgu-tuned.yml`: satu workflow (23 input, batas GitHub 25)

## Cara pakai
Jalankan workflow "MHGU Tuned" dari tab Actions, atau lewat launcher HTML.
Artifact bernama `<model>-<tag>`.
