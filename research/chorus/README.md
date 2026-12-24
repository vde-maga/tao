# Finding the most iconic moment of an opening

Work in progress. Nothing here is used by tao yet: `src/top_anime_openings/highlight.py` still picks the loudest stretch.

## Findings

- The moment ranking videos use is the entrance of the chorus. A 2026 survey found a single verse, pre-chorus and chorus in 100 of 108 openings ([Li 2026](https://www.mtosmt.org/issues/mto.26.32.1/mto.26.32.1.li.html)).
- `sf.json` and `sf2.json` hold the sections of 96 openings, labelled by [SongFormer](https://huggingface.co/ASLP-lab/SongFormer) (CC BY 4.0). In 14 well-known songs its chorus starts within 0.8 s of the first line of the chorus, as timed by Whisper.
- No service can be used for this. YouTube forbids scraping "most replayed", Apple forbids saving its previews, and Deezer allows sound only inside its widget.

## Results so far

Cross-validated: each opening is scored by a detector that never heard it. "Opens" means that the chorus starts within the first seconds of the excerpt.

| Detector | Openings | Within 1 s | Median error | Opens |
| --- | --- | --- | --- | --- |
| Loudest stretch (used today) | 75 | 21% | 6.21 s | 28% |
| Always the same second | 75 | 9% | 5.35 s | not measured |
| Logistic, `fit2.py` | 75 | 52% | 0.85 s | 61% |
| Small network, `nn.py` | 76 | 55% | 0.76 s | 59% |

"Always the same second" is a detector that only knows the position in the song.

## What is left

1. Finish `ens.py`, which combines both detectors on all labels, and keep the better one.
2. Train on every opening and store the weights in the package, with inference in numpy.
3. Start each clip at `chorus - overlay.card_seconds(...)`, so that the chorus arrives when the number card opens. For number one in a countdown pass `roll_from`. A start chosen by the user stays as it is.
4. Check it on a real video.

## Running it

The scripts were written for one machine and contain its paths. They expect mono 24 kHz audio in `wav/` and `wav2/`, which is not included. `more.py` downloads audio from AnimeThemes, `sf.py` and `sf2.py` label it, `aura2.py` computes the features, and `fit2.py`, `nn.py` and `ens.py` train and score.
