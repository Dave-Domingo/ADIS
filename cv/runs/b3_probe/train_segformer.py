"""Phase 4: fine-tune SegFormer-B2 on RescueNet, with pause/resume. Settings: docs/ml_plan.md (D14).

Modes
  --mode train   full run (resumes automatically if runs/<run_id>/last.pt exists)
  --mode smoke   overfit 8 fixed crops for 150 steps: loss must fall (wiring check)
  --mode probe   ~300 training steps + one val-fast pass: s/step, peak VRAM, epoch-time estimate

Pause / resume
  Create the file runs/<run_id>/PAUSE (cv/train.ps1 pause). At the next step the trainer saves a full
  checkpoint (model, optimizer, schedule, position in the epoch, best scores, GPU-time used) and exits.
  Running again with the same --run-id continues from that exact sample. Crops are generated from
  (seed, epoch, sample index), so a resumed run sees exactly the crops an uninterrupted run would.

Outputs in runs/<run_id>/: config.json, train.log, metrics.csv (one row per epoch), status.json,
last.pt (resume state), best/ (top checkpoints as Hugging Face folders, ready for ONNX export).
"""

import argparse
import csv
import datetime as dt
import json
import math
import os
import shutil
import sys
import time

import cv2
import numpy as np
import torch
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset

from evaluate_seg import BLOB_HIT, blobs  # identical blob definitions for training-curve and benchmark metrics

FLAG_PCT = 0.5  # an image is "flagged" if > 0.5% of its pixels are predicted Road-Blocked (as in evaluate_seg.py)

CLASSES = ["Background", "Water", "Building_No_Damage", "Building_Minor_Damage", "Building_Major_Damage",
           "Building_Total_Destruction", "Vehicle", "Road-Clear", "Road-Blocked", "Tree", "Pool"]
RB, RC, VEH = 8, 7, 6
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)

DEFAULTS = dict(
    init="nvidia/segformer-b2-finetuned-cityscapes-1024-1024",
    crop=1024, mix_blocked=0.50, mix_road=0.25, jitter=384, scale_min=0.8, scale_max=1.25,
    # run 1b additions (defaults keep run 1 behaviour): vehicle-centred crops, hard-negative crops from
    # no-Road-Blocked images (half centred on heavy building damage), configurable index + validation set
    mix_vehicle=0.0, mix_hardneg=0.0, hardneg_damage_share=0.5,
    sampling_index="sampling_index.npz", val_selection="selection_valfast.csv", val_every=1,
    blur_p=0.2, brightness=0.2, contrast=0.2, saturation=0.1,
    rb_penalty=3.0, lr=6e-5, head_lr_mult=10.0, weight_decay=0.01, warmup_epochs=1.0, poly_power=1.0,
    batch=2, accum=4, epoch_samples=3595, max_epochs=40, budget_hours=8.0, patience=8,
    val_tile=1024, val_overlap=256, workers=6, seed=1234, keep_best=3,
)


# ----------------------------------------------------------------------------- data
def read_rgb(path):
    return cv2.cvtColor(cv2.imread(path, cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)


def read_mask(path):
    m = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    return m[..., 0] if m.ndim == 3 else m


class CropDataset(Dataset):
    """Sample i of epoch e is fully determined by (seed, e, i): reproducible and resumable."""

    def __init__(self, data_dir, cfg, epoch=0, fixed=None):
        z = np.load(os.path.join(data_dir, cfg.get("sampling_index", "sampling_index.npz")))
        self.ids, self.shapes = z["ids"], z["shapes"]
        self.rb_yx, self.rb_off = z["rb_yx"], z["rb_offsets"]
        self.road_yx, self.road_off = z["road_yx"], z["road_offsets"]
        self.rb_imgs = np.flatnonzero(np.diff(self.rb_off) > 0)
        self.road_imgs = np.flatnonzero(np.diff(self.road_off) > 0)
        if "veh_yx" in z.files:  # v2 index (run 1b)
            self.veh_yx, self.veh_off = z["veh_yx"], z["veh_offsets"]
            self.veh_imgs = np.flatnonzero(np.diff(self.veh_off) > 0)
            self.hn_imgs = z["hn_imgs"]
            self.dmg_yx, self.dmg_off = z["dmg_yx"], z["dmg_offsets"]
        elif cfg.get("mix_vehicle", 0) or cfg.get("mix_hardneg", 0):
            raise SystemExit("mix_vehicle / mix_hardneg need sampling_index_v2.npz (cv/build_sampling_index_v2.py)")
        self.dir, self.cfg, self.epoch, self.fixed = data_dir, cfg, epoch, fixed

    def __len__(self):
        return len(self.fixed) if self.fixed is not None else self.cfg["epoch_samples"]

    def __getitem__(self, i):
        c = self.cfg
        key = self.fixed[i] if self.fixed is not None else (self.epoch, i)
        rng = np.random.default_rng([c["seed"], *key])
        u = rng.random()
        b1 = c["mix_blocked"]; b2 = b1 + c.get("mix_vehicle", 0.0)
        b3 = b2 + c["mix_road"]; b4 = b3 + c.get("mix_hardneg", 0.0)
        if u < b1:
            k = rng.choice(self.rb_imgs); pts = self.rb_yx[self.rb_off[k]:self.rb_off[k + 1]]
        elif u < b2:
            k = rng.choice(self.veh_imgs); pts = self.veh_yx[self.veh_off[k]:self.veh_off[k + 1]]
        elif u < b3:
            k = rng.choice(self.road_imgs); pts = self.road_yx[self.road_off[k]:self.road_off[k + 1]]
        elif u < b4:  # hard negative: an image with no Road-Blocked, often centred on a debris field
            k = rng.choice(self.hn_imgs); pts = self.dmg_yx[self.dmg_off[k]:self.dmg_off[k + 1]]
            if len(pts) == 0 or rng.random() >= c.get("hardneg_damage_share", 0.5):
                pts = None
        else:
            k = rng.integers(len(self.ids)); pts = None
        h, w = self.shapes[k]
        scale = rng.uniform(c["scale_min"], c["scale_max"])
        s = min(int(round(c["crop"] / scale)), h, w)  # source window size; resized to crop
        if pts is not None:
            cy, cx = pts[rng.integers(len(pts))] + rng.integers(-c["jitter"], c["jitter"] + 1, 2)
        else:
            cy, cx = rng.integers(0, h), rng.integers(0, w)
        y0 = int(np.clip(cy - s // 2, 0, h - s)); x0 = int(np.clip(cx - s // 2, 0, w - s))
        name = self.ids[k]
        img = read_rgb(os.path.join(self.dir, "images", f"{name}.jpg"))[y0:y0 + s, x0:x0 + s]
        lab = read_mask(os.path.join(self.dir, "labels", f"{name}_lab.png"))[y0:y0 + s, x0:x0 + s]
        if s != c["crop"]:
            img = cv2.resize(img, (c["crop"], c["crop"]), interpolation=cv2.INTER_LINEAR)
            lab = cv2.resize(lab, (c["crop"], c["crop"]), interpolation=cv2.INTER_NEAREST)
        # geometry: flips + 90-degree rotations (top-down imagery has no "up")
        if rng.random() < 0.5: img, lab = img[:, ::-1], lab[:, ::-1]
        if rng.random() < 0.5: img, lab = img[::-1], lab[::-1]
        r = int(rng.integers(4)); img, lab = np.rot90(img, r), np.rot90(lab, r)
        # photometric
        x = img.astype(np.float32) / 255.0
        x = x * (1 + rng.uniform(-c["brightness"], c["brightness"]))
        mean = x.mean(); x = (x - mean) * (1 + rng.uniform(-c["contrast"], c["contrast"])) + mean
        gray = x.mean(axis=2, keepdims=True); x = gray + (x - gray) * (1 + rng.uniform(-c["saturation"], c["saturation"]))
        if rng.random() < c["blur_p"]:
            x = cv2.GaussianBlur(x, (5, 5), 0)
        x = (np.clip(x, 0, 1) - MEAN) / STD
        return torch.from_numpy(np.ascontiguousarray(x.transpose(2, 0, 1))), \
            torch.from_numpy(np.ascontiguousarray(lab).astype(np.int64))


# ----------------------------------------------------------------------------- validation
def starts(size, tile, stride):
    if size <= tile:
        return [0]
    s = list(range(0, size - tile, stride)); s.append(size - tile); return s


@torch.no_grad()
def predict_image(model, rgb, tile, overlap, device):
    """Same sliding window + core stitching as evaluate_seg.py / score_tiles_seg.py."""
    h, w = rgb.shape[:2]
    x = (rgb.astype(np.float32) / 255.0 - MEAN) / STD
    out = np.zeros((h, w), np.uint8); m = overlap // 2
    for y in starts(h, tile, tile - overlap):
        for xx in starts(w, tile, tile - overlap):
            ch, cw = min(tile, h - y), min(tile, w - xx)
            crop = np.zeros((tile, tile, 3), np.float32); crop[:ch, :cw] = x[y:y + ch, xx:xx + cw]
            t = torch.from_numpy(crop.transpose(2, 0, 1))[None].to(device)
            with torch.autocast("cuda", dtype=torch.bfloat16):
                logits = model(pixel_values=t).logits
            logits = F.interpolate(logits.float(), size=(tile, tile), mode="bilinear", align_corners=False)
            cls = logits.argmax(1)[0, :ch, :cw].cpu().numpy().astype(np.uint8)
            l = m if xx > 0 else 0; r = cw - (m if xx + cw < w else 0)
            tp = m if y > 0 else 0; b = ch - (m if y + ch < h else 0)
            out[y + tp:y + b, xx + l:xx + r] = cls[tp:b, l:r]
    return out


def evaluate(model, val_dir, selection, cfg, device):
    import csv as _csv
    K = len(CLASSES); cm = np.zeros((K, K), np.int64)
    img_stats, blob_stats = {"pos": [], "neg": []}, [0, 0, 0, 0]
    rows = list(_csv.DictReader(open(os.path.join(val_dir, selection))))
    model.eval()
    for r in rows:
        rgb = read_rgb(os.path.join(val_dir, "images", f"{r['image']}.jpg"))
        lab = read_mask(os.path.join(val_dir, "labels", f"{r['image']}_lab.png"))
        pred = predict_image(model, rgb, cfg["val_tile"], cfg["val_overlap"], device)
        cm += np.bincount(lab.ravel().astype(np.int64) * K + pred.ravel(), minlength=K * K).reshape(K, K)
        # image- and blob-level, same definitions as evaluate_seg.py
        has_rb, flagged = bool((lab == RB).any()), 100 * float((pred == RB).mean()) > FLAG_PCT
        img_stats[("pos" if has_rb else "neg")].append(flagged)
        lab_b, pred_b = blobs(lab == RB), blobs(pred == RB)
        blob_stats[0] += sum((pred[b] == RB).mean() >= BLOB_HIT for b in lab_b); blob_stats[1] += len(lab_b)
        blob_stats[2] += sum((lab[b] == RB).mean() >= BLOB_HIT for b in pred_b); blob_stats[3] += len(pred_b)
    model.train()
    iou = lambda k: cm[k, k] / max(cm[k, :].sum() + cm[:, k].sum() - cm[k, k], 1)
    present = [k for k in range(K) if cm[k].sum()]
    return {"rb_iou": iou(RB), "rc_iou": iou(RC), "veh_iou": iou(VEH),
            "miou": float(np.mean([iou(k) for k in present])),
            "rb_precision": cm[RB, RB] / max(cm[:, RB].sum(), 1), "rb_recall": cm[RB, RB] / max(cm[RB].sum(), 1),
            "rb_called_clear_pct": 100 * cm[RB, RC] / max(cm[RB].sum(), 1),
            "blocked_images_flagged": sum(img_stats["pos"]), "blocked_images": len(img_stats["pos"]),
            "negative_images_flagged": sum(img_stats["neg"]), "negative_images": len(img_stats["neg"]),
            "blockages_found": int(blob_stats[0]), "blockages_labelled": int(blob_stats[1]),
            "pred_blobs_real": int(blob_stats[2]), "pred_blobs": int(blob_stats[3]),
            "images": len(rows), "confusion": cm.tolist()}


# ----------------------------------------------------------------------------- model / optim
def load_model(init):
    from transformers import SegformerForSemanticSegmentation
    for attempt in range(8):  # Hugging Face intermittently returns 5xx
        try:
            return SegformerForSemanticSegmentation.from_pretrained(
                init, num_labels=len(CLASSES), id2label=dict(enumerate(CLASSES)),
                label2id={c: i for i, c in enumerate(CLASSES)}, ignore_mismatched_sizes=True)
        except OSError as e:
            if os.path.isdir(init) or attempt == 7: raise
            print(f"download attempt {attempt + 1} failed ({e.__class__.__name__}); retrying", flush=True)
            time.sleep(5 * (attempt + 1))


def make_optimizer(model, cfg):
    head = [p for n, p in model.named_parameters() if n.startswith("decode_head")]
    body = [p for n, p in model.named_parameters() if not n.startswith("decode_head")]
    return torch.optim.AdamW([{"params": body, "lr": cfg["lr"]},
                              {"params": head, "lr": cfg["lr"] * cfg["head_lr_mult"]}],
                             weight_decay=cfg["weight_decay"])


def lr_factor(step, total, warmup):
    if step < warmup:
        return (step + 1) / warmup
    return max(0.0, 1 - (step - warmup) / max(1, total - warmup)) ** 1.0


# ----------------------------------------------------------------------------- run bookkeeping
class Run:
    def __init__(self, run_dir):
        self.dir = run_dir; os.makedirs(run_dir, exist_ok=True)
        self.log_f = open(os.path.join(run_dir, "train.log"), "a", encoding="utf-8")

    def log(self, msg):
        line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
        print(line, flush=True); self.log_f.write(line + "\n"); self.log_f.flush()

    def status(self, **kw):
        kw["updated"] = dt.datetime.now().isoformat(timespec="seconds")
        tmp = os.path.join(self.dir, "status.json.tmp")
        json.dump(kw, open(tmp, "w"), indent=2, default=float); os.replace(tmp, os.path.join(self.dir, "status.json"))

    @property
    def pause_requested(self):
        return os.path.exists(os.path.join(self.dir, "PAUSE"))


def gpu_vitals():
    """GPU temperature (C) and power draw (W) via nvidia-smi; empty if unavailable."""
    import subprocess
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu,power.draw", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5).stdout.strip().split(",")
        return {"gpu_temp_c": float(out[0]), "gpu_power_w": float(out[1])}
    except Exception:
        return {}


def sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def save_state(path, **state):
    tmp = path + ".tmp"; torch.save(state, tmp); os.replace(tmp, path)


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--mode", choices=["train", "smoke", "probe"], default="train")
    ap.add_argument("--data", default="data/rescuenet_train")
    ap.add_argument("--val", default="data/rescuenet_val")
    ap.add_argument("--runs", default="cv/runs")
    ap.add_argument("--probe-steps", type=int, default=300)
    for k, v in DEFAULTS.items():
        ap.add_argument(f"--{k.replace('_', '-')}", type=type(v), default=None)
    args = ap.parse_args()

    run = Run(os.path.join(args.runs, args.run_id))
    cfg_path = os.path.join(run.dir, "config.json")
    if os.path.exists(cfg_path):  # resuming: the original config wins (budget may be extended)
        cfg = json.load(open(cfg_path))
        if args.budget_hours is not None:
            cfg["budget_hours"] = args.budget_hours
    else:
        cfg = {k: (getattr(args, k) if getattr(args, k) is not None else v) for k, v in DEFAULTS.items()}
        cfg.update(mode=args.mode, data=args.data, val=args.val, created=dt.datetime.now().isoformat(timespec="seconds"),
                   torch=torch.__version__)
        json.dump(cfg, open(cfg_path, "w"), indent=2)
        shutil.copy(__file__, os.path.join(run.dir, "train_segformer.py"))
    if os.path.exists(os.path.join(run.dir, "PAUSE")):
        os.remove(os.path.join(run.dir, "PAUSE"))

    torch.manual_seed(cfg["seed"]); torch.backends.cudnn.benchmark = True
    device = "cuda"
    model = load_model(cfg["init"]).to(device).train()
    opt = make_optimizer(model, cfg)
    steps_per_epoch = math.ceil(cfg["epoch_samples"] / (cfg["batch"] * cfg["accum"]))
    total_steps = steps_per_epoch * cfg["max_epochs"]
    warmup = int(cfg["warmup_epochs"] * steps_per_epoch)
    weights = torch.ones(len(CLASSES), device=device); weights[RB] = cfg["rb_penalty"]

    st = dict(epoch=0, sample=0, step=0, gpu_seconds=0.0, best=[], bad_epochs=0, history=[])
    last_path = os.path.join(run.dir, "last.pt")
    if args.mode == "train" and os.path.exists(last_path):
        ck = torch.load(last_path, map_location=device, weights_only=False)
        model.load_state_dict(ck["model"]); opt.load_state_dict(ck["opt"]); st = ck["st"]
        run.log(f"RESUME epoch {st['epoch']} sample {st['sample']} step {st['step']} "
                f"gpu_time {st['gpu_seconds'] / 3600:.2f} h")
    else:
        run.log(f"START mode={args.mode} init={cfg['init']} steps/epoch={steps_per_epoch}")

    def checkpoint(reason):
        save_state(last_path, model=model.state_dict(), opt=opt.state_dict(), st=st, cfg=cfg)
        run.log(f"checkpoint saved ({reason}) epoch {st['epoch']} sample {st['sample']} step {st['step']}")

    # ---- smoke: overfit 8 fixed crops
    if args.mode == "smoke":
        ds = CropDataset(args.data, cfg, fixed=[(999, i) for i in range(8)])
        xb, yb = zip(*[ds[i] for i in range(8)])
        xb, yb = torch.stack(xb).to(device), torch.stack(yb).to(device)
        losses = []
        for it in range(150):
            for g in opt.param_groups: g["lr"] = g.setdefault("base_lr", g["lr"])
            idx = torch.arange(it * 2, it * 2 + 2) % 8
            with torch.autocast("cuda", dtype=torch.bfloat16):
                logits = model(pixel_values=xb[idx]).logits
            loss = F.cross_entropy(F.interpolate(logits.float(), size=yb.shape[-2:], mode="bilinear"), yb[idx], weight=weights)
            opt.zero_grad(set_to_none=True); loss.backward(); opt.step(); losses.append(loss.item())
            if it % 25 == 0 or it == 149: run.log(f"smoke step {it} loss {loss.item():.4f}")
        first, last = np.mean(losses[:10]), np.mean(losses[-10:])
        run.log(f"SMOKE loss first-10 avg {first:.4f} -> last-10 avg {last:.4f} ({'PASS' if last < 0.5 * first else 'CHECK'})")
        return

    # ---- train / probe
    t_budget = cfg["budget_hours"] * 3600
    peak_mem = 0
    while st["epoch"] < cfg["max_epochs"]:
        ds = CropDataset(args.data, cfg, epoch=st["epoch"])
        order = list(range(st["sample"], len(ds)))
        dl = DataLoader(torch.utils.data.Subset(ds, order), batch_size=cfg["batch"], shuffle=False,
                        num_workers=cfg["workers"], pin_memory=True, persistent_workers=False, drop_last=False)
        loss_sum = n_loss = 0; micro = 0; t_last = time.time(); t_epoch = time.time()
        for xb, yb in dl:
            xb, yb = xb.to(device, non_blocking=True), yb.to(device, non_blocking=True)
            with torch.autocast("cuda", dtype=torch.bfloat16):
                logits = model(pixel_values=xb).logits
            loss = F.cross_entropy(F.interpolate(logits.float(), size=yb.shape[-2:], mode="bilinear"), yb, weight=weights)
            (loss / cfg["accum"]).backward()
            loss_sum += loss.item(); n_loss += 1; micro += 1; st["sample"] += len(xb)
            if micro % cfg["accum"] == 0:
                f = lr_factor(st["step"], total_steps, warmup)
                for i, g in enumerate(opt.param_groups):
                    g["lr"] = cfg["lr"] * (cfg["head_lr_mult"] if i == 1 else 1) * f
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                opt.step(); opt.zero_grad(set_to_none=True); st["step"] += 1
                now = time.time(); st["gpu_seconds"] += now - t_last; t_last = now
                peak_mem = max(peak_mem, torch.cuda.max_memory_allocated() / 1e9)
                if st["step"] % 50 == 0:
                    vitals = gpu_vitals()
                    run.status(state="running", epoch=st["epoch"], sample=st["sample"], epoch_samples=len(ds),
                               step=st["step"], loss=loss_sum / n_loss, lr=opt.param_groups[0]["lr"],
                               gpu_hours=st["gpu_seconds"] / 3600, budget_hours=cfg["budget_hours"],
                               best_rb_iou=(st["best"][0][0] if st["best"] else None), peak_vram_gb=peak_mem, **vitals)
                    run.log(f"epoch {st['epoch']} step {st['step']} sample {st['sample']}/{len(ds)} "
                            f"loss {loss_sum / n_loss:.4f} lr {opt.param_groups[0]['lr']:.2e} peakVRAM {peak_mem:.1f}GB "
                            f"GPU {vitals.get('gpu_temp_c')}C {vitals.get('gpu_power_w')}W")
                if args.mode == "train" and st["step"] % 200 == 0 and st["sample"] < len(ds):
                    checkpoint("safety")  # limits loss on a crash/power cut to ~2.5 min
                if args.mode == "probe" and st["step"] >= args.probe_steps:
                    break
                if run.pause_requested:
                    checkpoint("pause"); run.status(state="paused", epoch=st["epoch"], sample=st["sample"],
                                                    step=st["step"], gpu_hours=st["gpu_seconds"] / 3600)
                    run.log("PAUSED. Resume with: cv/train.ps1 resume"); return
                if st["gpu_seconds"] >= t_budget:
                    break
        train_loss = loss_sum / max(n_loss, 1)
        opt.zero_grad(set_to_none=True)  # drop leftover micro-batches that didn't fill an accumulation step

        if args.mode == "probe":
            sec_per_step = (time.time() - t_epoch) / max(st["step"], 1)
            t0 = time.time(); val = evaluate(model, args.val, cfg.get("val_selection", "selection_valfast.csv"), cfg, device); t_val = time.time() - t0
            epoch_min = (sec_per_step * steps_per_epoch + t_val) / 60
            fits = int(min(cfg["max_epochs"], t_budget // (epoch_min * 60)))
            run.log(f"PROBE {st['step']} steps: {sec_per_step:.2f} s/step ({sec_per_step / (cfg['batch'] * cfg['accum']):.3f} s/crop), "
                    f"peak VRAM {peak_mem:.1f} GB, val-fast {t_val / 60:.1f} min ({val['images']} imgs), "
                    f"est. epoch {epoch_min:.1f} min incl. val, epochs in {cfg['budget_hours']:.0f} h budget: {fits}")
            val.pop("confusion", None)
            run.log(f"PROBE val-fast after {st['step']} steps: RB IoU {val['rb_iou']:.3f} RC IoU {val['rc_iou']:.3f} "
                    f"Veh IoU {val['veh_iou']:.3f} mIoU {val['miou']:.3f} (not meaningful yet, wiring check only)")
            json.dump({"sec_per_step": sec_per_step, "peak_vram_gb": peak_mem, "val_fast_min": t_val / 60,
                       "epoch_min_incl_val": epoch_min, "epochs_in_budget": fits, "val_fast": val},
                      open(os.path.join(run.dir, "probe.json"), "w"), indent=2, default=float)
            return

        epoch_done = st["sample"] >= len(ds)
        if not epoch_done:  # budget exhausted mid-epoch
            checkpoint("budget"); run.log("BUDGET reached mid-epoch; extend with --budget-hours and resume"); break

        if (st["epoch"] + 1) % cfg.get("val_every", 1) != 0 and st["epoch"] + 1 < cfg["max_epochs"]:
            # validation skipped this epoch (val_every > 1): checkpoint and move on
            run.log(f"EPOCH {st['epoch']} done: train loss {train_loss:.4f} | validation skipped "
                    f"(val_every={cfg['val_every']}) | {(time.time() - t_epoch) / 60:.1f} min | GPU {st['gpu_seconds'] / 3600:.2f} h")
            st["epoch"] += 1; st["sample"] = 0
            checkpoint("epoch end")
            if st["gpu_seconds"] >= t_budget:
                run.log("BUDGET reached at epoch end"); break
            if run.pause_requested:
                run.status(state="paused", epoch=st["epoch"], sample=0, step=st["step"], gpu_hours=st["gpu_seconds"] / 3600)
                run.log("PAUSED at epoch boundary. Resume with: cv/train.ps1 resume"); return
            continue

        t0 = time.time(); val = evaluate(model, args.val, cfg.get("val_selection", "selection_valfast.csv"), cfg, device)
        st["gpu_seconds"] += time.time() - t0
        confusion = val.pop("confusion")
        with open(os.path.join(run.dir, "confusion_epochs.jsonl"), "a") as f:  # for the VA error heat map
            f.write(json.dumps({"epoch": st["epoch"], "classes": CLASSES, "matrix_label_by_pred": confusion}) + "\n")
        row = dict(epoch=st["epoch"], step=st["step"], train_loss=train_loss, lr=opt.param_groups[0]["lr"], **val,
                   gpu_hours=st["gpu_seconds"] / 3600, epoch_minutes=(time.time() - t_epoch) / 60, **gpu_vitals())
        st["history"].append(row)
        new_file = not os.path.exists(os.path.join(run.dir, "metrics.csv"))
        with open(os.path.join(run.dir, "metrics.csv"), "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(row.keys()))
            if new_file: w.writeheader()
            w.writerow(row)
        run.log(f"EPOCH {st['epoch']} done: train loss {train_loss:.4f} | val-fast RB IoU {val['rb_iou']:.3f} "
                f"(P {val['rb_precision']:.3f} R {val['rb_recall']:.3f}) RC {val['rc_iou']:.3f} Veh {val['veh_iou']:.3f} "
                f"mIoU {val['miou']:.3f} | blockages found {val['blockages_found']}/{val['blockages_labelled']}, "
                f"blobs real {val['pred_blobs_real']}/{val['pred_blobs']}, no-blockage imgs flagged "
                f"{val['negative_images_flagged']}/{val['negative_images']} | {row['epoch_minutes']:.1f} min | GPU {row['gpu_hours']:.2f} h")

        # keep top-k checkpoints by val RB IoU (Hugging Face folders, ready for ONNX export)
        name = f"epoch{st['epoch']:02d}_rb{val['rb_iou']:.3f}"
        if len(st["best"]) < cfg["keep_best"] or val["rb_iou"] > st["best"][-1][0]:
            model.save_pretrained(os.path.join(run.dir, "best", name))
            st["best"].append((val["rb_iou"], name)); st["best"].sort(reverse=True)
            for _, old in st["best"][cfg["keep_best"]:]:
                shutil.rmtree(os.path.join(run.dir, "best", old), ignore_errors=True)
            st["best"] = st["best"][:cfg["keep_best"]]
        st["bad_epochs"] = 0 if val["rb_iou"] >= st["best"][0][0] else st["bad_epochs"] + 1

        st["epoch"] += 1; st["sample"] = 0
        checkpoint("epoch end")
        if st["bad_epochs"] >= cfg["patience"]:
            run.log(f"EARLY STOP: no val RB IoU improvement for {cfg['patience']} epochs"); break
        if st["gpu_seconds"] >= t_budget:
            run.log("BUDGET reached at epoch end"); break
        if run.pause_requested:
            run.status(state="paused", epoch=st["epoch"], sample=0, step=st["step"], gpu_hours=st["gpu_seconds"] / 3600)
            run.log("PAUSED at epoch boundary. Resume with: cv/train.ps1 resume"); return

    summary = dict(state="finished", epochs=st["epoch"], steps=st["step"], gpu_hours=st["gpu_seconds"] / 3600,
                   best=st["best"], history=st["history"],
                   # provenance for Model Manager
                   model_parameters=sum(p.numel() for p in model.parameters()),
                   init_weights=cfg["init"], init_license="NVIDIA Source Code License for SegFormer (non-commercial; D12)",
                   parent_checkpoint_sha256=(sha256(os.path.join(cfg["init"], "model.safetensors"))
                                             if os.path.isdir(cfg["init"]) else None),
                   training_data="RescueNet train split, 3,595 images (Figshare, CC0)",
                   crop_mix={k: cfg.get(k) for k in ("mix_blocked", "mix_vehicle", "mix_road", "mix_hardneg")},
                   validation_data=f"RescueNet val split; per-epoch selection on {cfg.get('val_selection')}",
                   code_sha256=sha256(os.path.join(run.dir, "train_segformer.py")),
                   config_sha256=sha256(os.path.join(run.dir, "config.json")),
                   torch=torch.__version__, gpu=torch.cuda.get_device_name(0))
    json.dump(summary, open(os.path.join(run.dir, "summary.json"), "w"), indent=2, default=float)
    run.status(**{k: v for k, v in summary.items() if k != "history"})
    run.log(f"FINISHED: best checkpoints {st['best']}")


if __name__ == "__main__":
    main()
