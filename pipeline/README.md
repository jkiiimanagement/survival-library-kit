# Pipeline

Scripts that turn source material into the box's library. **Runs on the build
machine (Intel MacBook) or rented cloud GPU — never on the box.** Each step reads
`meta/catalog.csv`, does its job, and writes its result back. Rerunnable: work
already done is skipped.

## Steps (see docs/BUILD-SPEC.md §Content pipeline for the full version)

1. **Curate** — per topic, pick 3–5 best videos + 1–2 manuals. Add a catalog row
   each, with source_url, category path, topic_id, tags, priority, quality, license.
2. **Fetch** — download each source_url to staging. Pull existing caption tracks
   here; only transcribe (step 5) what has none.
3. **Normalize** — ffmpeg to H.264 MP4 720p (480p long-tail), faststart. OCR scans.
4. **Thumbnail + chapters** — poster frame, contact sheet, scene-change marks.
5. **Transcribe** — faster-whisper (GPU), only where no caption track exists.
6. **Chunk + embed** — 200–400 word chunks with timestamps/pages into search.db
   (sqlite-vec + FTS5), tagged with topic path, species/material, priority, quality.
7. **Topic summaries** — draft each topic's `_topic.md` summary + phrase list; review.
8. **Build image** — rsync box/ to the NVMe; run the regression test.
9. **Back up** — the 4TB master is the source of truth.

## Validator

`python3 validate_catalog.py` — run before any build. Checks category paths,
topic ids, non-blank quality/license, duplicate ids, and dangling cross-links.
Exit 0 = clean. The build must not run on a non-zero exit.

## Example catalog row (fill every column; quality and license are required)

```
id       : v-00001
type     : video
path     : 05-food-process/field-dressing/elk/elk-field-dress-gutless-01.mp4
title    : Field dressing an elk — gutless method
category : 05
subcategory : field-dressing
topic_id : t-0501
tags     : elk,gutless,quarter,backcountry
species_material_tool : elk
difficulty : 2            (1 easiest — 5 hardest)
duration_s : 1140
quality  : 4             (1 poor — 5 excellent; your own rating)
priority : primary       (primary | supporting)
source_url : https://...
source_name : Montana FWP
license  : pd            (pd | cc-by | cc-by-sa | licensed | personal | unknown)
transcript : (filled by pipeline)
indexed_at : (filled by pipeline)
notes    : Skip first 0:30 intro
```

## Regression set

`pipeline/regression/` holds the 50 canned questions, each with an expected topic
path and expected primary source. `docs/BUILD-SPEC.md` §Definition of working:
a change that lowers the pass rate is not done.
