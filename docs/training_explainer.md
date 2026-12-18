# How the obstacle model was trained

> **Working document from the hackathon (October 2026).** Written by Claude under Dave Domingo's direction, as the team's working record during the event. Addresses and paths were removed, and the wording was edited for readability afterwards. Facts, numbers and decisions are unchanged. It records plans as they stood at the time, and some planned parts were never built. For example, scoring in SAS Event Stream Processing was planned and later replaced by a batch run. The [README](../README.md) describes the finished system.

This is a plain-language account of how the road-blockage model was trained and tested. The full technical record is in [`ml_plan.md`](ml_plan.md).

## Summary

A **SegFormer-B2** segmentation model was fine-tuned, a type of vision transformer. It labels every pixel of a drone image as one of 11 classes, including **road blocked**. Training started from a model NVIDIA had already trained on street scenes, which is called transfer learning. It then ran for 40 passes, then a 12-pass follow-up run, over **3,595 hand-labeled drone images** taken after a hurricane (RescueNet).

Blocked roads are rare, at 1.6% of pixels. To compensate, training showed the model extra blockage examples and penalized missed blockages more heavily. Every pass was scored on held-out images, and the best version was picked by the score that matters once the model is deployed. The final comparison was against an existing public model, on 60 test images neither model had seen.

## The pieces

| Question | Answer |
|---|---|
| **What does the model do?** | *Semantic segmentation*. For every pixel, it picks one of 11 classes (background, water, 4 building-damage levels, vehicle, road-clear, **road-blocked**, tree, pool). Groups of road-blocked pixels become obstacle reports. |
| **Which model?** | SegFormer-B2, a transformer-based segmentation network with 27.4M parameters (about 110 MB). It was chosen for its balance of accuracy and size. It also had to fit SAS ESP's 4 GB GPU and the Viya upload limits. |
| **Where did it start?** | NVIDIA's public SegFormer-B2, already trained on Cityscapes. Cityscapes is a set of 1024 px street photos showing roads, cars, buildings and vegetation. Its 19-class output layer was replaced with the 11 RescueNet classes, and the whole network was retrained. The model already knew roads and had to learn disaster damage. |
| **What data?** | RescueNet, a public-domain (CC0) set of drone images taken after Hurricane Michael, with pixel-level labels drawn by people. It has 3,595 training images, 449 validation images and 450 test images. The three sets were checked and have zero overlap. |
| **How does one training step work?** | The step cuts a 1024×1024 crop from a full-resolution image. The model predicts a class for each pixel. The prediction is compared with the human label, and the mismatch is called the **loss**. All 27M weights are then adjusted slightly to reduce the loss, using gradient descent with the AdamW optimizer. Each step uses 8 crops, and training repeated this about 18,000 times. |
| **What's an epoch?** | One pass of 3,595 crops, about one per training image. The first run was 40 epochs and took 5.3 hours on an RTX 5070 Ti. |
| **How was the rare class handled?** | Two ways. **Crop sampling** centered half the crops on a blockage. Random crops would contain one only 6% of the time. **A 3× penalty** applied to missed blockage pixels. Together these went too far at first and caused too many false alarms. Later runs corrected this (see below). |
| **What else helps it generalize?** | Random flips and 90° rotations, because top-down images have no fixed "up". Small zoom changes, for different flight heights. Mild color and brightness changes and blur, for different cameras, weather and orthophoto resampling. Images are never shrunk, because scale matters. In early tests, detection failed at 5 cm per pixel and worked at 2 cm per pixel. |
| **How do we know it learned instead of memorizing?** | After every epoch it was scored on **163 validation images it never trained on**. 63 of them contain blockages and 100 don't, so false alarms count. Training loss fell from 1.30 to 0.36 while validation scores rose. Blocked-road IoU went from 0.17 to 0.46, and mean IoU from 0.31 to 0.56. |
| **How was the final version picked?** | Ten checkpoints were kept. Each was re-scored with a **decision threshold**, which sets how sure the model must be before it calls a road blocked. The best checkpoint and threshold pair won. The threshold is built into the exported model file. |
| **How was it judged?** | The gate was to beat the public baseline on the full 449-image validation set without getting worse on roads or vehicles. The final claim would be a before and after comparison on 60 untouched test images, with confidence intervals. The plan also included a check on an orthophoto built with OpenDroneMap from its public Brighton Beach sample photos. |

## The key metric

**IoU (intersection over union)** looks at every pixel that is labeled blocked, predicted blocked, or both. It is the share of those pixels where label and prediction agree. A score of 1.0 is a perfect outline, and 0 means no overlap.

We also report two other measures. **Precision** is the share of flagged pixels that are truly blocked, which reflects false alarms. **Recall** is the share of truly blocked pixels the model finds, which reflects misses.

## What we learned

1. **A model trained on ground-level photos can't see from above.** The stock object detector found 0 of 6 cars in the Brighton Beach orthophoto. Aerial training data was needed.
2. **Resolution matters more than expected.** The same model found 5 of 6 cars at 2 cm per pixel and none at 5 cm.
3. **Rare classes need care, and the correction can overshoot.** Our first settings made the model flag too much. A calibration check and a controlled pilot run compared a 1× and a 3× penalty. The penalty changed how readily the model called a pixel blocked, and left its ability to recognize blockages about the same. A threshold could therefore fix it without retraining from scratch, which saved GPU time.
4. **Pick models by the score that matters in deployment.** The raw score swung from epoch to epoch. Selecting by the threshold-adjusted score kept a lucky epoch from being picked too early.

## The training runs in order

**1. First run (Oct 14, 5.3 GPU hours, 40 passes).** Training used many blockage examples, because blockages are rare. The model learned to find blockages well. It found more of them than the public model used for comparison.

**2. It overcorrected.** Half of its practice crops contained blockages, so it learned to expect them too often. On the quick check set, which was mostly blockage scenes, it scored about the same as the public model. The **full** check set is mostly normal scenes, like the real world. There it raised false alarms on **1 in 4 clean scenes**, against **1 in 7** for the public model. Its score was 0.34 to 0.36 against the target of 0.39, so it **failed the quality gate.**

**3. What the failure showed.** First, the model has to be judged on scenes in their natural proportions instead of a blockage-heavy sample. Second, it needs practice on the confusing cases, such as debris fields beside destroyed houses that are **not** on a road. It was also weaker on vehicles (0.63 against 0.73), which had less practice time.

**4. A short follow-up run (run 1b, Oct 15).** This run continued from the trained model with a different practice mix. Blockage examples dropped to 20%, and vehicles made up another 20%. The remaining **40% were damaged scenes with no blocked road**, so the model could learn what not to flag. The learning rate was low and the run lasted 12 passes. Every pass was scored on the full check set.

**5. The test it had to pass.** It had to beat the public model's score on the full check set without getting worse on clear roads or vehicles. Only then would the **final test** run, on 60 test images that no version of our model had seen.

**6. Result of the follow-up run (Oct 15, 2.5 GPU hours).** False alarms on clean scenes dropped. The model could now be tuned to raise **exactly as many false alarms as the public model**. At that setting it **found fewer real blockages**, about 50% against 63%. Its overall score settled at **0.36, against 0.39** for the public model, so it still failed the gate. Two different training recipes had both stopped at 0.36. That pointed to **model size**, since ours has 27 million parameters and the public model has 64 million. The run fixed how readily the model flagged blockages. The remaining gap appeared to come from model capacity.

**7. Testing the size explanation (Oct 15).** A statistical check showed the 0.03 gap was unlikely to be chance. The next step was a **larger model with 47 million parameters** (SegFormer-B3). The public model has 64 million. It used everything learned so far from the start, with a balanced practice mix, no extra penalty and scoring on realistic scenes. The run was planned at about 9.5 hours. If it closed the gap, model size was the bottleneck. If not, the limit was the training data, and the smaller, faster model would stay.

**8. The larger model didn't help (Oct 15, 7.5 GPU hours).** It scored **0.34**. That is statistically the same as the smaller model (0.36) and still below the public model (0.39). **Model size was not the bottleneck.** The smaller model was kept, because it scored as well and is smaller and faster. Three recipes and two model sizes all landed around 0.35. The public model's edge may come from how it was trained. Its training data and recipe are not published, so it is unknown whether the validation split was used. The fair comparison is the 60 test images neither model had seen.

**9. The final test (Oct 17).** On **60 test images our models never saw**, the chosen model **found 81% of blocked-road areas**, against 70% for the public model. It also **called a blocked road clear less often**, at 8.7% against 12.5%. For an EOC this is the most dangerous mistake. In return, it raised more false alarms on heavily damaged scenes, 6 of 10 against 2 of 10. In the ADIS design those go to a human reviewer before reaching the map. It is weaker on vehicles and clear roads. It is **less than half the size** of the public model (55 MB against 257 MB), so it fits SAS's upload limits and runs faster. With only 60 test images, the lead is not statistically proven.

## Reproducibility

Every run stores its full settings, a copy of the training code, per-epoch metrics and SHA-256 fingerprints, in `cv/runs/<run>/`. Data downloads are checked against MD5 checksums. Code and results are in this repository. Details are in [`ml_plan.md`](ml_plan.md).
