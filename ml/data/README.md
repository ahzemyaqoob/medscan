# Dataset

MedScan's AI model was trained and tested on a public chest X-ray dataset from Kaggle. **The images are not part of this repository** (they belong to their original authors, and they are large). This folder contains only the files needed to rebuild exactly the same dataset and the same split.

## 1. Official source

| | |
|---|---|
| Name | Dataset: COVID / Bacterial / Viral / Normal / Emphysema |
| Platform | Kaggle (published by the user *minhnhat232*) |
| **Official link** | <https://www.kaggle.com/datasets/minhnhat232/dataset-covid-bacterial-viral-normal-emphysema> |
| Kaggle ID | `minhnhat232/dataset-covid-bacterial-viral-normal-emphysema` (version 1) |
| Licence and original sources | stated on the Kaggle page above; the images come from several public collections. Please read the page and cite the original sources when you reuse the images |

A Kaggle account is needed to download the dataset. Nothing from the dataset is re-published here.

## 2. Which part of the download is used

The download has two versions of the same X-rays:

| Folder in the download | Content | Images | Used |
|---|---|---|---|
| `Dataset_5_Class_Crop/` | cropped and **augmented** copies | 14,851 | no |
| `Dataset_5_Class_Original/` | original images | 11,725 | **yes** |

Only `Dataset_5_Class_Original/` is used. The Crop version contains augmented copies of the same X-rays, which would inflate the results; augmentation is applied during training anyway.

```
Dataset_5_Class_Original/
├── train/        Covid-19 (1,024)  Emphysema (2,013)  Normal (2,617)  Pneumonia-Bacterial (2,400)  Pneumonia-Viral (1,325)
├── validation/   Covid-19 (129)    Emphysema (251)    Normal (327)    Pneumonia-Bacterial (301)    Pneumonia-Viral (166)
└── test/         Covid-19 (128)    Emphysema (252)    Normal (327)    Pneumonia-Bacterial (300)    Pneumonia-Viral (165)
```

The folder names map to the five classes of MedScan: `Pneumonia-Bacterial` → Bacterial Pneumonia, `Covid-19` → COVID-19, `Emphysema` → Emphysema, `Normal` → Normal, `Pneumonia-Viral` → Viral Pneumonia. The dataset's own train/validation/test folders were **not** used for the split (see section 4).

## 3. How to get the images

**Option A (automatic, recommended).** Run `../notebooks/01_data_preparation.ipynb` in Google Colab with a Kaggle API token (see section 8 of the main [`README.md`](../../README.md#8-reproducing-the-ai-results)). The notebook downloads the dataset with `kagglehub`, selects the original version, cleans it and creates the split.

**Option B (manual).**
1. Download the dataset from the link above and unzip it.
2. In notebook 01 set `DATA_SOURCE = 'folder'` and `LOCAL_FOLDER = r"<path to the unzipped folder>"`.
3. Run the notebook. It still uses only `Dataset_5_Class_Original`.

## 4. Cleaning and split

| Step | Result |
|---|---|
| Image files found | 11,725 |
| Unreadable or unlabelled files | 0 / 0 |
| Exact duplicates removed (MD5) | 1 |
| **Final dataset** | **11,724 images** |
| Near-duplicate groups (perceptual hash, distance ≤ 4 of 64 bits) | 2,088 groups with 4,969 images (kept, each group in one split only) |

| Class | Train | Validation | Test | Total |
|---|---|---|---|---|
| Bacterial Pneumonia | 2,114 | 455 | 432 | 3,001 |
| COVID-19 | 897 | 199 | 185 | 1,281 |
| Emphysema | 1,775 | 387 | 354 | 2,516 |
| Normal | 2,374 | 452 | 444 | 3,270 |
| Viral Pneumonia | 1,174 | 243 | 239 | 1,656 |
| **Total** | **8,334** | **1,736** | **1,654** | **11,724** |

**Preprocessing:** 8-bit grayscale, resized to 224 × 224 (bicubic), the same function in training and in the web application.

**Split method:** an own stratified, duplicate-aware split (`StratifiedGroupKFold`, 20 folds → 14 train / 3 validation / 3 test), random seed 42. The dataset's own 80/10/10 folders were not used because 1,277 near-duplicate groups cross them, which would leak test images into training.

## 5. Files in this folder

| File | Content | In the repository |
|---|---|---|
| `train.csv`, `val.csv`, `test.csv` | the exact split: `rel_path` (preprocessed image), `label`, `label_idx`, `group_id`, `md5`, `orig_path` (path inside `Dataset_5_Class_Original`) | yes |
| `classes.json` | class order = output order of the model | yes |
| `dataset_info.json` | counts, cleaning results, split method, seed | yes |
| `all_images_metadata.csv` | every image with size, colour mode, hashes, intensity and split | yes |
| `images_224.zip`, `images_224/` | the preprocessed 224 × 224 images (about 289 MB), rebuilt by notebook 01 | no |
| `demo_images/` | a small fixed set of test images for the sample cases of the web application, created by `python -m ml.select_demo_images --dataset "<path>"` from the main folder | no |
| the raw dataset | any local copy of the Kaggle download | no |

With `orig_path` and `md5` in the CSV files, anyone can check that they use exactly the same images in the same split.
