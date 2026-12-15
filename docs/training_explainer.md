# How we trained the obstacle model (plain-language explainer)

> **Working document from the hackathon (October 2026).** It is kept as written, apart from removed addresses and paths. It records plans as they stood at the time, and some planned parts were never built. For example, scoring in SAS Event Stream Processing was planned and later replaced by a batch run. The [README](../README.md) describes the finished system.

## 30-second version

> We fine-tuned a **SegFormer-B2** segmentation model, a modern vision transformer, to label every pixel
> of a drone image as one of 11 classes, including **"road blocked"**. We started from a model NVIDIA had
> already trained on street scenes (transfer learning), then trained it for 40 passes over
> **3,595 hand-labelled post-hurricane drone images** (RescueNet). Because blocked roads are rare (1.6% of
> pixels), we deliberately showed the model more blockage examples and penalised missed blockages.
> We validated every pass on held-out images, picked the best version by a deployment-relevant score, and
> benchmark it against an existing public model on 60 test images it never saw.

## The pieces, one at a time

| Question | Answer |
|---|---|
| **What does the model do?** | *Semantic segmentation*: for every pixel, it picks one of 11 classes (background, water, 4 building-damage levels, vehicle, road-clear, **road-blocked**, tree, pool). Blobs of "road-blocked" pixels become obstacle reports. |
| **Which model?** | SegFormer-B2: a transformer-based segmentation network, 27.4M parameters (~110 MB). Chosen for a good accuracy/size trade-off and because it must fit SAS ESP's 4 GB GPU and Viya upload limits. |
| **Where did it start?** | **Transfer learning.** NVIDIA's public SegFormer-B2 already trained on Cityscapes (street photos at 1024 px: roads, cars, buildings, vegetation). We replaced its 19-class output layer with our 11 classes and retrained everything. It is like hiring someone who already knows roads and teaching them disaster damage. |
| **What data?** | RescueNet: drone images after Hurricane Michael with pixel-level labels drawn by people (public domain, CC0). Train 3,595 images / validation 449 / test 450, kept strictly separate (verified: zero overlap). |
| **How does one training step work?** | (1) Cut a 1024×1024 crop from a full-resolution image. (2) Model predicts a class per pixel. (3) Compare with the human label; the mismatch is the **loss**. (4) Nudge all 27M weights slightly to reduce the loss (gradient descent, AdamW optimizer). Repeat ~18,000 times (8 crops per step). |
| **What's an epoch?** | One pass of 3,595 crops (≈ one per training image). We ran 40 epochs: 5.3 hours on an RTX 5070 Ti. |
| **How did we handle the rare class?** | Two levers: **(a) crop sampling.** Half the crops are centred on a blockage (random crops would contain one only 6% of the time). **(b) A 3× penalty** on missed blockage pixels. Together these over-did it early (too many false alarms), which we caught and corrected (below). |
| **What else helps it generalize?** | Random flips and 90° rotations (top-down imagery has no "up"), small zoom changes (different flight altitudes), mild colour/brightness changes and blur (different cameras, weather, orthophoto resampling). Images are never shrunk: scale matters (the model failed at 5 cm/pixel and worked at 2 cm/pixel). |
| **How do we know it's learning, not memorizing?** | After every epoch it is scored on **163 validation images it never trains on** (63 with blockages, 100 without, so false alarms count). Training loss fell 1.30 → 0.36 while validation scores rose (blocked-road IoU 0.17 → 0.46; mean IoU 0.31 → 0.56). |
| **How is the final version picked?** | Ten checkpoints were kept. Each is re-scored with a **decision threshold** ("how sure must the model be before calling a road blocked?"), and we pick the best checkpoint + threshold. The threshold is then built into the exported model file. |
| **How is it judged?** | Gate: beat the public baseline on the full 449-image validation set without degrading roads or vehicles. Final claim: **before/after on 60 untouched test images** with confidence intervals, plus our own drone orthophoto (Brighton Beach). |

## Key metric, in one sentence

**IoU (intersection over union)**: of all pixels that are *either* labelled blocked *or* predicted blocked, the
share where both agree. 1.0 = perfect outline, 0 = no overlap. We also report **precision** (of what we flag,
how much is real: the false-alarm side) and **recall** (of real blockages, how much we find: the miss side).

## What we learned along the way (good for Q&A)

1. **A model trained on ground-level photos can't see from above.** The stock object detector found 0 of 6
   cars in our orthophoto, so we needed aerial training data.
2. **Resolution matters more than expected.** The same model found 5 of 6 cars at 2 cm/pixel and none at 5 cm.
3. **Rare classes need care, and you can overdo it.** Our first settings made the model flag too much.
   A diagnostic (calibration check) and a controlled pilot run (1× vs 3× penalty) showed the penalty only
   shifted *how eagerly* it says "blocked", not *how well* it recognizes blockages. So we fixed it with a
   threshold instead of retraining from scratch, saving GPU time.
4. **Pick models by the score that matters in deployment.** The raw score swung epoch to epoch; selecting
   by the threshold-adjusted score avoided stopping early on a lucky number.

## The story so far, in plain language (for when you have to explain it)

**1. First training run (Oct 14, 5.3 GPU hours, 40 passes).** We taught the model using lots of blockage
examples, because blockages are rare. It learned to find blockages well, finding *more* of them than the
public model we compare against.

**2. It over-learned that lesson.** Because half of what it practised on contained blockages, it came to
believe blockages are common. On our quick check set (mostly blockage scenes) it looked about as good as
the public model. On the **full** check set, which is mostly normal scenes like the real world, it raised
false alarms on **1 in 4 clean scenes** versus **1 in 7** for the public model. So it **did not pass our
quality gate.** Its score was 0.34–0.36 against the target 0.39.

**3. Why that is a useful failure.** It showed us two things: (a) we must judge the model on scenes in their
real proportions, not a blockage-heavy sample, and (b) the model needs to practise on the *confusing*
cases, such as debris fields near destroyed houses that are **not** on a road. It was also weaker on
vehicles (0.63 vs 0.73), which got less practice time.

**4. The fix: a short "refresher" training run (run 1b, Oct 15).** Instead of starting over, we take the
trained model and give it a different practice mix: fewer blockage examples (20%), more vehicles (20%),
and **40% "trick" examples**, damaged scenes with **no** blocked road, so it learns what *not* to flag.
It learns gently (small adjustments), for 12 passes, and is now graded every pass on the full,
realistic check set.

**5. How we'll know it worked.** It must beat the public model's score on the full check set without
getting worse on clear roads or vehicles. Only then do we run the **final exam**: 60 test images that no
version of our model has ever seen, comparing before vs after.

**6. What the refresher did (Oct 15, 2.5 GPU hours).** It fixed the over-eagerness: false alarms on clean
scenes dropped, and it can now be tuned to raise **exactly as many false alarms as the public model**.
But at that same false-alarm level, it **finds fewer real blockages** (about 50% vs 63%). Its overall score
settled at **0.36 vs the public model's 0.39**, so it still doesn't pass our gate. Two quite different
training recipes both topping out at 0.36 points to **model size**: ours has 27 million parameters, the
public model 64 million. The model has learned *when* to speak up; the remaining gap is in *how much it can see*.

**7. Testing the size explanation (Oct 15).** A statistical check confirmed the 0.03 gap is real, not luck.
So we're training a **bigger model (64 million parameters, the same size as the public model)** with everything
we learned baked in from the start: a balanced practice mix, no extra penalty, and grading on realistic
scenes. It runs about 9.5 hours. If it closes the gap, model size was the bottleneck. If it doesn't, the limit
is the training data itself, and the smaller, faster model stays our pick.

**8. The bigger model didn't help (Oct 15, 7.5 GPU hours).** The 64-million-parameter version, trained with
everything we'd learned, scored **0.34**, statistically the same as our smaller model (0.36) and still below the
public model (0.39). So **size wasn't the bottleneck**. We keep the smaller model: it's equally good, under half
the size, and faster to run in SAS. Since three different recipes and two model sizes all land around 0.35, the
public model's edge likely comes from how it was trained (or from having seen our check images). The final,
fair comparison is on the 60 test images neither model has seen.

**9. The final exam (Oct 17).** On **60 test images that our models never saw**, the champion **caught 81%
of blocked-road areas vs 70% for the public model**, and **wrongly called a blocked road "clear" less often**
(8.7% vs 12.5%, the most dangerous mistake for an EOC). The trade-off: it raises more false alarms on heavily
damaged scenes (6 of 10 vs 2 of 10), which in our design go to a human reviewer rather than straight onto the
map. It's weaker on vehicles and clear roads, and it's **less than half the size** (55 MB vs 257 MB), so it fits
SAS's upload limits and runs faster. With only 60 test images the lead is a trend, not a statistical proof.

**Demo one-liner:** *"On images it had never seen, our model caught 81% of road blockages versus 70% for a
public model twice its size, and was less likely to call a blocked road clear."*

**One-liner:** *"Our first model was over-eager. It found more blockages than the benchmark but cried wolf
too often on normal scenes. We diagnosed why, and retrained it on the hard 'look-alike' cases so it
learns what not to flag."*

## Reproducibility

Every run stores its full settings, a copy of the training code, per-epoch metrics, and SHA-256 fingerprints
(`cv/runs/<run>/`). Data downloads are checksum-verified. Code and results are versioned in the team's
private GitHub repo. Details: `docs/ml_plan.md`.
