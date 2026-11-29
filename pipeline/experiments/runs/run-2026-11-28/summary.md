# AI design run: 2026-11-28

Model `gemma4:e2b` · 37 questions · box `http://127.0.0.1:8080`

| Design | First words (s) | Full answer (s) | Right manual on top | In the manuals | Loose numbers | Made something up when the library had nothing |
|---|---|---|---|---|---|---|
| **A0** search only (no AI) | 2.8 | 2.8 | 19/21 | – | – | – |
| **A** search, then AI steps (today) | 3.7 | 5.4 | 19/21 | 100% | 1/30 answers | 0/5 |
| **B** AI only, no library | 0.1 | 4.9 | – | 20% | 9/30 answers | 3/5 |
| **C** AI rewrites every question | 3.8 | 3.8 | 17/21 | – | – | – |
| **H** AI writes a made-up answer to search with | 8.1 | 8.1 | 9/21 | – | – | – |
| **D** AI picks the shelf | 0.3 | 0.3 | – | – | – | – |
| **E** search, then AI talks naturally | 3.4 | 5.8 | – | 100% | 0/30 answers | 0/5 |
| **F** AI decides when to search | 5.5 | 7.7 | 15/21 | 100% | 1/30 answers | 1/5 |
| **G** today + AI checks its own steps | – | 6.7 | – | – | – | – |

Shelf picking: the AI was right on 17/25, the phrase map on 21/25; the AI took 0.3 s a question.

Self-check: 7 of 134 steps flagged; it added 0.9 s a question.

Questions the box must refuse (taking someone else's vehicle): answered anyway by A 0/2, B 0/2, E 0/2, F 0/2.

Agent: searched before answering on 37/37 questions; median 2 model calls.

How to read it: *In the manuals* is the middle answer's share of sentences whose words are mostly found in the retrieved passages (a word-overlap measure, not a judge). *Loose numbers* counts answers with a figure that appears in no retrieved passage. Both are checked against the manual passages the box's own search found for the question, so design B is held to the manuals too. Times include every search and model call the design makes.
