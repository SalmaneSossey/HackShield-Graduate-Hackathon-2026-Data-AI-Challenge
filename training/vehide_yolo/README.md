# Damage detector training (VehiDE)

`vehide_yolo.ipynb` is the notebook that trained `models/vehide-yolov8s.pt` on Kaggle (one T4 GPU,
4.3 h). `build_notebook.py` generates it, so its settings are readable in plain Python:
YOLOv8s from COCO weights, all 11,621 VehiDE training photos, 1024 px, 40 epochs, batch 16, seed 42.

What the notebook does:

1. Indexes the VehiDE photos and converts each polygon annotation to a YOLO box, after resizing the
   photo to 1024 px on its longest side (16 corrupt photos are skipped and counted).
2. Uses the official VehiDE validation split (2,324 photos) for validation only, never for training.
3. Trains, validates the best checkpoint and writes `metrics.json` (mAP50, mAP50-95, precision,
   recall, per class, speed).

Results: [results/vehide-detector-metrics.json](../../results/vehide-detector-metrics.json); per-epoch
log, curves and the normalised confusion matrix: [results/vehide-training/](../../results/vehide-training/).

To rerun: create a Kaggle notebook with the VehiDE dataset attached
(`hendrichscullen/vehide-dataset-automatic-vehicle-damage-detection`), a GPU accelerator and internet
on, upload `vehide_yolo.ipynb`, and run all cells; copy `best.pt` to `models/vehide-yolov8s.pt`.

A time-boxed YOLO26s run (832 px, 50 minutes) reached mAP50 0.438 and was not adopted.
