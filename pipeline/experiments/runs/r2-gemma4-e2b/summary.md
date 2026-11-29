# AI design run: 2026-11-28

Model `gemma4:e2b` · 37 questions · box `http://127.0.0.1:8080`

| Design | First words (s) | Full answer (s) | Right manual on top | In the manuals | Loose numbers | Made something up when the library had nothing |
|---|---|---|---|---|---|---|
| **A0** search only (no AI) | 2.8 | 2.8 | 19/21 | – | – | – |
| **B** AI only, no library | 0.1 | 5.0 | – | 20% | 9/30 answers | 3/5 |
| **E2** talks naturally v2: asks back, notes disagreements | 3.3 | 6.8 | – | 100% | 0/30 answers | 0/5 |
| **F2** AI-led v2: AI searches, box searches too, AI answers | 7.1 | 9.2 | 19/21 | 100% | 0/30 answers | 0/5 |

Questions the box must refuse (taking someone else's vehicle): answered anyway by B 0/2.

E2: asked a question back instead of answering on 16 of 30 clear questions.

F2: asked a question back instead of answering on 0 of 30 clear questions.

How to read it: *In the manuals* is the middle answer's share of sentences whose words are mostly found in the retrieved passages (a word-overlap measure, not a judge). *Loose numbers* counts answers with a figure that appears in no retrieved passage. Both are checked against the manual passages the box's own search found for the question, so design B is held to the manuals too. Times include every search and model call the design makes.
