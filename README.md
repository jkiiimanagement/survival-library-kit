# Offline Survival Library — the kit

A library that answers questions from manuals you choose, with the page each answer came from. It runs on your own
computer with no internet. Phones and tablets on the same Wi-Fi use it in a browser.

The step-by-step build guides (PDF) walk through everything below, one command at a time.

## Quick start (Linux, macOS, Raspberry Pi OS, Jetson)

```
./setup.sh            # once: private Python folder, packages, two small search models (about 225 MB)
                      # put PDF or text manuals in library/manuals/<shelf>/
./build-library.sh    # reads the manuals and builds the search index (run again after adding manuals)
./start.sh            # then open http://localhost:8080
```

Needs Python 3.10 or newer, `curl`, and `pdftotext` / `pdftoppm` (the "poppler" package). Scanned PDFs also need
`tesseract` and `./build-library.sh --ocr`.

## Folders

```
library/manuals/<shelf>/   your PDFs and text files. Shelves: general, water, fire, shelter, food, medical, power,
                           building, vehicles, navigation, radio, safety, sanitation, codes (meta/shelves.yaml)
library/zim/               Kiwix reference files (.zim): Wikipedia, medical references, repair guides
library/videos/            your own videos (matched to questions by file name)
build/                     the search index (made by build-library.sh; safe to delete and rebuild)
models/                    the two search models (downloaded by setup.sh)
app/                       the page your phone opens
box/                       the server and the answer logic
pipeline/                  the tools that read manuals and build the index
meta/                      topics, phrases, word lists, and a catalog of freely downloadable sources
tests/                     run with: .venv/bin/pip install pytest && .venv/bin/python -m pytest -q
```

## AI-written steps (optional)

Without a language model the library shows the manual's own words: the passage, its key lines, the page. With
[Ollama](https://ollama.com) running on the same computer it also writes short numbered steps from those passages,
each tied to its source: `SBOX_MODEL=<model name> ./start.sh`.

## Answer styles, and how they were tested

With a model running, the app offers three styles from a switch above the message box: **Quick steps** (short cited
steps), **Talk it through** (a written reply from the same passages) and **Deep** (the model also chooses one more
search). In all three the manual's own words are shown first, the library's refusals run before any model, a reply
that cites nothing is marked, and a figure that is in none of the passages shown is called out.

The designs were measured on a Jetson Orin Nano Super (8 GB) with two models before any of this was built in. The
write-up, including what did not work, is `docs/ai-design-log.html` (also on the kit's site). The test program is
`pipeline/experiments/ai_stages.py`; each run's summary is under `pipeline/experiments/runs/`. It only asks
questions of a running box, so you can repeat it on your own library:

```
python3 pipeline/experiments/export_questions.py --out questions.json
python3 pipeline/experiments/ai_stages.py --questions questions.json --out runs/mine --model <your model>
```

## Rules the library follows

- The manual's own words are shown above anything the AI writes. A step with no source is marked.
- It does not answer from memory, and says "not in the library" when nothing matches.
- It does not serve instructions for making weapons or explosives, defeating vehicle anti-theft systems, or
  "plastic to fuel" drum methods.
- It is a reference, not a doctor, electrician or engineer. Check a second source before acting.

## What is not included

No manuals, books, videos or reference files. `meta/reference_library.csv` lists free sources with their links and
licenses; download them from the publisher. Keep to what each license allows.

## License

Copyright (C) 2026 the Offline Survival Library authors. This program is free software: you can redistribute it
and/or modify it under the terms of the GNU General Public License, version 3 or (at your option) any later version.
It comes with NO WARRANTY. See `LICENSE`. (The kit reads Kiwix files with python-libzim, which is GPL-3.0-or-later,
so the kit carries the same license.) The search models and each manual or reference file keep their own licenses.

## On a Jetson Orin Nano (the full box)

`jetson/` holds five scripts that turn a freshly set-up Jetson into the box: full power mode, a data drive at
`/data`, the tools and the AI model, start on boot, and the box's own Wi-Fi. Follow Build Guide 2; run them in order.
They were written from the record of the original build and have not yet been run on a blank board.
