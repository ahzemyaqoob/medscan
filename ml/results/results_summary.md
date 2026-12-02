# MedScan AI module - results summary
Generated 2026-10-21 11:28 | dataset `minhnhat232/dataset-covid-bacterial-viral-normal-emphysema` | seed 42

## Dataset
* Images after cleaning: **11724** (found 11725; removed 0 unreadable,
  0 unlabelled, 1 exact duplicates, 0 label conflicts)
* Classes: Bacterial Pneumonia (3001), COVID-19 (1281), Emphysema (2516), Normal (3270), Viral Pneumonia (1656); imbalance ratio 2.553
* Data source: kaggle (Dataset_5_Class_Original only)
* Split (own stratified, duplicate-aware split 70/15/15 (seed 42)): train 8334, validation 1736, test 1654
* Preprocessing: 8-bit grayscale, resized to 224x224 (bicubic)

## Training
| model | parameters_M | epochs_run | best_epoch | best_val_loss | val_accuracy | val_macro_f1 | training_time_min | time_per_epoch_s | device |
|---|---|---|---|---|---|---|---|---|---|
| ResNet-50 | 23.5200 | 13 | 3 | 0.2991 | 0.8727 | 0.8665 | 10.3000 | 47.5000 | Tesla T4 |
| EfficientNet-B0 | 4.0100 | 15 | 5 | 0.2763 | 0.8906 | 0.8821 | 11.0000 | 44.0000 | Tesla T4 |
| ConvNeXt-Tiny | 27.8200 | 13 | 3 | 0.2794 | 0.8934 | 0.8835 | 12.7000 | 58.6000 | Tesla T4 |

## Test-set comparison
| model | accuracy | balanced_accuracy | macro_precision | macro_recall | macro_f1 | macro_auc | cohen_kappa | ece | cpu_ms_mean | parameters_M | model_size_MB |
|---|---|---|---|---|---|---|---|---|---|---|---|
| ResNet-50 | 0.8615 | 0.8675 | 0.8564 | 0.8675 | 0.8566 | 0.9764 | 0.8241 | 0.0452 | 122.6150 | 23.5183 | 94.3906 |
| EfficientNet-B0 | 0.8634 | 0.8564 | 0.8540 | 0.8564 | 0.8539 | 0.9758 | 0.8253 | 0.0509 | 38.4282 | 4.0140 | 16.3537 |
| ConvNeXt-Tiny | 0.8767 | 0.8722 | 0.8658 | 0.8722 | 0.8682 | 0.9785 | 0.8422 | 0.0415 | 120.6031 | 27.8240 | 111.3620 |

95% CI macro F1: ResNet-50 [0.8413, 0.8723], EfficientNet-B0 [0.8386, 0.8706], ConvNeXt-Tiny [0.8518, 0.8837]
Pairwise McNemar tests (Bonferroni-corrected):
| model_A | model_B | only_A_correct | only_B_correct | both_correct | both_wrong | p_value | p_bonferroni | significant_at_0.05 |
|---|---|---|---|---|---|---|---|---|
| ResNet-50 | EfficientNet-B0 | 77 | 80 | 1348 | 149 | 0.8732 | 1.0000 | False |
| ResNet-50 | ConvNeXt-Tiny | 50 | 75 | 1375 | 154 | 0.0314 | 0.0942 | False |
| EfficientNet-B0 | ConvNeXt-Tiny | 53 | 75 | 1375 | 151 | 0.0630 | 0.1890 | False |

## Selected model: ConvNeXt-Tiny
ConvNeXt-Tiny has the highest test macro F1 (0.8682; next best ResNet-50 0.8566, difference 0.0117 >= 0.01). McNemar test ConvNeXt-Tiny vs ResNet-50: p = 0.0314, Bonferroni-corrected p = 0.0942 (difference not statistically significant).

### Per-class results (ConvNeXt-Tiny)
| class | precision | recall | f1 | auc | support |
|---|---|---|---|---|---|
| Bacterial Pneumonia | 0.8273 | 0.7431 | 0.7829 | 0.9607 | 432 |
| COVID-19 | 0.9529 | 0.9838 | 0.9681 | 0.9989 | 185 |
| Emphysema | 0.9915 | 0.9859 | 0.9887 | 0.9998 | 354 |
| Normal | 0.9384 | 0.9955 | 0.9661 | 0.9988 | 444 |
| Viral Pneumonia | 0.6190 | 0.6527 | 0.6354 | 0.9342 | 239 |

### Confidence thresholds (ConvNeXt-Tiny)
| threshold | share_of_cases_above | accuracy_above | accuracy_below |
|---|---|---|---|
| 0.5000 | 0.9946 | 0.8802 | 0.2222 |
| 0.6000 | 0.9541 | 0.8973 | 0.4474 |
| 0.7000 | 0.9069 | 0.9127 | 0.5260 |
| 0.8000 | 0.8495 | 0.9288 | 0.5823 |
| 0.9000 | 0.7340 | 0.9621 | 0.6409 |
| 0.9500 | 0.6336 | 0.9752 | 0.7063 |

## Figures
* `fig01_class_distribution.png`
* `fig02_sample_images.png`
* `fig03_image_resolution.png`
* `fig04_intensity_by_class.png`
* `fig05_split_distribution.png`
* `fig06_augmentation_examples.png`
* `fig07_training_curves_convnext_tiny.png`
* `fig07_training_curves_efficientnet_b0.png`
* `fig07_training_curves_resnet50.png`
* `fig08_validation_comparison.png`
* `fig09_confusion_matrix_convnext_tiny.png`
* `fig09_confusion_matrix_efficientnet_b0.png`
* `fig09_confusion_matrix_resnet50.png`
* `fig10_per_class_metrics.png`
* `fig11_roc_curves.png`
* `fig12_reliability_diagram.png`
* `fig13_model_comparison.png`
* `fig14_confidence_distribution.png`
* `fig15_gradcam_examples_convnext_tiny.png`
* `fig16_gradcam_model_comparison.png`
* `fig17_misclassified_convnext_tiny.png`

## Limitations to discuss
* Public dataset merged from several sources -> possible source bias (see fig03/fig04); not validated on clinical data.
* Single random split; no external test set.
* Research prototype - not a certified medical device (EU MDR 2017/745); output is decision support only.
