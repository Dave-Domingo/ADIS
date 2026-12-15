Baseline benchmark v1 (frozen 2026-10-14). Do not overwrite. This is the headline before/after set.

Model:   rbh227/rescuenet-segformer (SegFormer-B3), cv/models/rescuenet-segformer/segformer_1024x1024.onnx
Data:    60 RescueNet TEST images (selection_v1.csv), includes all 16 v0 images:
         9 mixed (blocked + clear road; all that exist in the test split), 31 blocked (1.0-32.5% blocked, median 9.4%),
         10 clear-road controls, 10 hard negatives (heavy building damage, no labelled blockage)
Method:  cv/evaluate_seg.py --selection selection_v1.csv, tile 1024, overlap 256, GPU (CUDA), onnxruntime-gpu 1.31
Results: metrics.json, per_image.csv (incl. rb_tp/rb_fp/rb_fn for paired comparisons), <id>_compare.jpg, eval_log.txt

Headline: Road-Blocked IoU 0.448 (95% bootstrap CI 0.328-0.557) | precision 0.701 | recall 0.553
          blockages found 37/53 | flagged blobs real 46/74 | blocked scenes flagged 33/40
          no-blockage images falsely flagged 4/20 (clear-road controls 2/10, hard negatives 2/10)
          blocked-road pixels called clear 12.5% | mean IoU 0.651

Compare a new model with a PAIRED bootstrap over the same 60 images (resample images, recompute both IoUs,
look at the distribution of the difference), not by checking whether the two CIs overlap.
