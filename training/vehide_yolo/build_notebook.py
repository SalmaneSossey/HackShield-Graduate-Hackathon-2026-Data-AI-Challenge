"""Generates vehide_yolo.ipynb (the Kaggle training notebook)."""
import json

cells = [
("md", """# VehiDE damage detector (YOLOv8s, 1024 px) for VeriClaim

Team Argonath, HackShield 2026. Trains a YOLOv8s detector on VehiDE (Apache 2.0, Kaggle `hendrichscullen/vehide-dataset-automatic-vehicle-damage-detection`) so the claim pipeline can turn photos into image evidence.

Steps: locate data, convert VIA polygons to YOLO boxes, train, evaluate, export `best.pt`, metrics and a few sample photos."""),
("code", """# Settings
SEED = 42
TRAIN_SUBSET = None   # training images used (None = all)
IMG_SIZE = 1024
EPOCHS = 40
BATCH = 16
MODEL = "yolov8s.pt"

# VehiDE class code -> English name (order = YOLO class id)
CLASSES = {
    "tray_son": "scratch",
    "mop_lom": "dent",
    "rach": "crack",
    "be_den": "broken_light",
    "mat_bo_phan": "missing_part",
    "thung": "puncture",
    "vo_kinh": "broken_glass",
}"""),
("code", """!pip install -q ultralytics\nimport ultralytics; print("ultralytics", ultralytics.__version__)"""),
("code", """import glob, json, os, random, shutil
from pathlib import Path
from PIL import Image

train_json = glob.glob("/kaggle/input/**/0Train_via_annos.json", recursive=True)[0]
val_json = glob.glob("/kaggle/input/**/0Val_via_annos.json", recursive=True)[0]
# index every image in the dataset by file name (val photos live in another folder)
IMAGES = {}
for p in glob.glob("/kaggle/input/**/*", recursive=True):
    if p.lower().endswith((".jpg", ".jpeg", ".png")):
        IMAGES.setdefault(Path(p).name, Path(p))
folders = sorted({str(p.parent) for p in IMAGES.values()})
print(train_json, val_json, len(IMAGES), "images in", folders, sep="\\n")"""),
("code", """OUT = Path("/kaggle/working/yolo_data")
ids = {k: i for i, k in enumerate(CLASSES)}
stats = {"kept_boxes": 0, "dropped_boxes": 0, "missing_images": 0, "corrupt_images": 0, "unknown_class": 0}

def convert(data, names, split):
    (OUT / "images" / split).mkdir(parents=True, exist_ok=True)
    (OUT / "labels" / split).mkdir(parents=True, exist_ok=True)
    for name in names:
        src = IMAGES.get(name)
        if src is None:
            stats["missing_images"] += 1
            continue
        try:
            img = Image.open(src).convert("RGB")
        except OSError:   # a few VehiDE files are corrupt: skip and count them
            stats["corrupt_images"] += 1
            continue
        W, H = img.size
        scale = IMG_SIZE / max(W, H)
        if scale < 1:   # pre-resize once: much faster epochs
            img = img.resize((round(W * scale), round(H * scale)))
        img.save(OUT / "images" / split / name, quality=92)
        lines = []
        for r in data[name]["regions"]:
            if r["class"] not in ids:
                stats["unknown_class"] += 1
                continue
            x0, x1 = max(0, min(r["all_x"])), min(W, max(r["all_x"]))
            y0, y1 = max(0, min(r["all_y"])), min(H, max(r["all_y"]))
            if x1 - x0 < 2 or y1 - y0 < 2:
                stats["dropped_boxes"] += 1
                continue
            cx, cy = (x0 + x1) / 2 / W, (y0 + y1) / 2 / H
            lines.append(f"{ids[r['class']]} {cx:.6f} {cy:.6f} {(x1-x0)/W:.6f} {(y1-y0)/H:.6f}")
            stats["kept_boxes"] += 1
        (OUT / "labels" / split / (Path(name).stem + ".txt")).write_text("\\n".join(lines))
    return len(names)

train_data = json.load(open(train_json))
val_data = json.load(open(val_json))
rng = random.Random(SEED)
train_names = sorted(n for n in train_data if n in IMAGES)
val_names = sorted(n for n in val_data if n in IMAGES)
if len(val_names) < 0.5 * len(val_data):
    # official val photos not shipped: hold out 15% of the train split instead
    print(f"only {len(val_names)}/{len(val_data)} val photos found -> holding out 15% of train")
    rng.shuffle(train_names)
    cut = int(0.15 * len(train_names))
    val_names, train_names = train_names[:cut], train_names[cut:]
    val_data = train_data
    VAL_SOURCE = "15% held out from the official train split"
else:
    VAL_SOURCE = "official val split"
rng.shuffle(train_names)
train_names = train_names[:TRAIN_SUBSET] if TRAIN_SUBSET else train_names
n_train = convert(train_data, train_names, "train")
n_val = convert(val_data, val_names, "val")
yaml = OUT / "vehide.yaml"
yaml.write_text(f"path: {OUT}\\ntrain: images/train\\nval: images/val\\nnames:\\n" +
                "".join(f"  {i}: {n}\\n" for i, n in enumerate(CLASSES.values())))
print(n_train, "train images,", n_val, "val images", stats)"""),
("code", """from ultralytics import YOLO

model = YOLO(MODEL)
model.train(data=str(yaml), epochs=EPOCHS, imgsz=IMG_SIZE, batch=BATCH, device=0,
            seed=SEED, workers=4, project="/kaggle/working/runs", name="vehide", exist_ok=True)"""),
("code", """best = YOLO("/kaggle/working/runs/vehide/weights/best.pt")
m = best.val(data=str(yaml), imgsz=IMG_SIZE, device=0)
names = list(CLASSES.values())
metrics = {
    "model": MODEL, "epochs": EPOCHS, "val_source": VAL_SOURCE, "train_images": n_train, "val_images": n_val,
    "conversion": stats,
    "mAP50": float(m.box.map50), "mAP50_95": float(m.box.map),
    "precision": float(m.box.mp), "recall": float(m.box.mr),
    "per_class_mAP50": {names[c]: float(m.box.ap50[i]) for i, c in enumerate(m.box.ap_class_index)},
    "speed_ms_per_image": m.speed,
}
json.dump(metrics, open("/kaggle/working/metrics.json", "w"), indent=2)
print(json.dumps(metrics, indent=2))"""),
("code", """# Export: weights + a few val photos for local demo claims
shutil.copy("/kaggle/working/runs/vehide/weights/best.pt", "/kaggle/working/best.pt")
samples = Path("/kaggle/working/samples"); samples.mkdir(exist_ok=True)
val_imgs = sorted((OUT / "images" / "val").glob("*.jpg"))
random.Random(SEED).shuffle(val_imgs)
for p in val_imgs[:15]:
    shutil.copy(p, samples / p.name)
shutil.rmtree(OUT)   # keep the output small
print(os.listdir("/kaggle/working"))"""),
]

nb = {"cells": [], "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
      "language_info": {"name": "python"}}, "nbformat": 4, "nbformat_minor": 5}
for kind, src in cells:
    c = {"cell_type": "markdown" if kind == "md" else "code", "metadata": {}, "source": src}
    if kind == "code":
        c.update(execution_count=None, outputs=[])
    nb["cells"].append(c)
json.dump(nb, open("vehide_yolo.ipynb", "w"), indent=1)
