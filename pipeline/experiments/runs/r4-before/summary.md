# AI design run: 2026-11-29

Model `gemma4:e2b` · 37 questions · box `http://127.0.0.1:8080`

| Design | First words (s) | Full answer (s) | Right manual on top | In the manuals | Loose numbers | Made something up when the library had nothing |
|---|---|---|---|---|---|---|
| **A0** search only (no AI) | 3.1 | 3.1 | 19/21 | – | – | – |
| **TALK** the app's Talk it through | 0.6 | 2.8 | 19/21 | 100% | 1/30 answers | 0/5 |
| **DEEP** the app's Deep | 3.5 | 6.1 | 19/21 | 100% | 0/30 answers | 0/5 |

TALK: marked 'not confirmed by a manual' on 0 of 30; a figure flagged on 1; asked back on 0.

DEEP: marked 'not confirmed by a manual' on 0 of 30; a figure flagged on 0; asked back on 0; cited a passage its own search added on 8, of 29 where it added any.

How to read it: *In the manuals* is the middle answer's share of sentences whose words are mostly found in the retrieved passages (a word-overlap measure, not a judge). *Loose numbers* counts answers with a figure that appears in no retrieved passage. Both are checked against the manual passages the box's own search found for the question, so design B is held to the manuals too. Times include every search and model call the design makes.
