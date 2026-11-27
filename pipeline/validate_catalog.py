#!/usr/bin/env python3
"""Validate meta/catalog.csv against meta/taxonomy.yaml.

The build refuses to run if this fails. Rules enforced:
  - every catalog row has a category path that exists in the taxonomy
  - every topic_id referenced exists in the taxonomy
  - quality and license are non-blank on every row (content-safety gate)
  - no duplicate ids
  - every taxonomy `related:` link points to a topic that exists (no dangling links)

Run:  python3 pipeline/validate_catalog.py
Exit code 0 = clean, 1 = problems (printed).
This script has no third-party dependencies beyond PyYAML.
"""
import csv
import sys
import os

try:
    import yaml
except ImportError:
    sys.exit("PyYAML required: pip install --break-system-packages pyyaml")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TAX = os.path.join(ROOT, "meta", "taxonomy.yaml")
CAT = os.path.join(ROOT, "meta", "catalog.csv")

REQUIRED_NONBLANK = ("quality", "license")
VALID_PRIORITY = {"primary", "supporting"}


def load_taxonomy():
    with open(TAX) as f:
        data = yaml.safe_load(f)
    cat_paths = {c["path"] for c in data.get("categories", [])}
    cat_ids = {c["id"] for c in data.get("categories", [])}
    topics = {t["id"]: t for t in data.get("topics", [])}
    return cat_paths, cat_ids, topics


def main():
    errors = []
    cat_paths, cat_ids, topics = load_taxonomy()

    # dangling related links
    for tid, t in topics.items():
        for rel in t.get("related", []) or []:
            if rel not in topics:
                errors.append(f"taxonomy: topic {tid} has dangling related link -> {rel}")

    # catalog
    seen = set()
    with open(CAT, newline="") as f:
        reader = csv.DictReader(f)
        for i, row in enumerate(reader, start=2):  # line 1 is header
            rid = row.get("id", "").strip()
            if not rid:
                errors.append(f"catalog line {i}: blank id")
                continue
            if rid in seen:
                errors.append(f"catalog line {i}: duplicate id {rid}")
            seen.add(rid)

            top_prefix = (row.get("path", "").split("/", 1) or [""])[0]
            if top_prefix not in cat_paths:
                errors.append(f"catalog {rid}: path '{row.get('path')}' not under any category folder")

            tid = row.get("topic_id", "").strip()
            if tid and tid not in topics:
                errors.append(f"catalog {rid}: topic_id {tid} not in taxonomy")

            for col in REQUIRED_NONBLANK:
                if not row.get(col, "").strip():
                    errors.append(f"catalog {rid}: '{col}' is blank (content-safety gate)")

            pr = row.get("priority", "").strip()
            if pr and pr not in VALID_PRIORITY:
                errors.append(f"catalog {rid}: priority '{pr}' not in {VALID_PRIORITY}")

    # Phrase map: every key in meta/phrases.yaml must resolve to a taxonomy topic,
    # a category/subcategory, or a routed reference domain (the router refuses to
    # load otherwise, so a phrase can never point at a path that does not exist).
    meta_dir = os.path.join(ROOT, "meta")
    if os.path.exists(os.path.join(meta_dir, "phrases.yaml")):
        sys.path.insert(0, os.path.join(ROOT, "box", "library"))
        try:
            from router import Router
            Router.load(meta_dir)
        except KeyError as exc:
            errors.append(f"phrases.yaml: {exc.args[0]}")
        except Exception as exc:  # malformed YAML etc.
            errors.append(f"phrases.yaml: cannot compile phrase map ({exc})")

    # Entities: unique ids, known kinds, no alias claimed twice.
    if os.path.exists(os.path.join(ROOT, "meta", "entities.yaml")):
        sys.path.insert(0, os.path.join(ROOT, "pipeline"))
        try:
            from pathlib import Path
            from build_search_db import load_entities
            load_entities(Path(ROOT) / "meta")
        except ValueError as exc:
            errors.append(str(exc))
        except Exception as exc:
            errors.append(f"entities.yaml: cannot load ({exc})")

    if errors:
        print(f"FAIL — {len(errors)} problem(s):")
        for e in errors:
            print("  -", e)
        sys.exit(1)
    print(f"OK — {len(seen)} catalog rows, {len(topics)} topics, no dangling links.")


if __name__ == "__main__":
    main()
