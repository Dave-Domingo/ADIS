Baseline benchmark (frozen 2026-10-13). Do not overwrite.

Model:   rbh227/rescuenet-segformer (Hugging Face, SegFormer-B3), exported to
         cv/models/rescuenet-segformer/segformer_1024x1024.onnx (see export_info.json)
Data:    16 RescueNet TEST images (selection.csv): 4 mixed, 8 blocked, 4 controls
Method:  cv/evaluate_seg.py, tile 1024, overlap 256, CPU onnxruntime
Results: metrics.json, per_image.csv, <id>_compare.jpg, eval_log.txt

Headline: Road-Blocked IoU 0.34 | precision 0.64 | recall 0.42
          blockages found 9/14 | flagged blobs real 12/20 | blocked scenes flagged 11/12 | controls falsely flagged 1/4
          blocked-road pixels called clear 13.5%

Second benchmark (own data): Brighton Beach orthophoto at 2 cm: 5/6 cars, 0 false Road-Blocked
(odm/datasets/brighton_beach/seg_2cm).
