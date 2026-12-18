# Own tests

- `questions.jsonl`, `key.jsonl`: 24 questions in the kit's format, checked by `tools/score.py`. Run: `python eval/run.py` (add `--kit` to run the 45 scenarios the same way).
- `retrieval.jsonl`: 41 questions, each with the file and clause that decide it and the kind of source. Run: `python eval/retrieval.py`; `INDEX_BASELINE=1` gives the index before the changes, `RETRIEVAL=1..4` each step.

Results are in [../EVALUATION.md](../EVALUATION.md).
- `paraphrase_questions.jsonl`: the kit's 53 questions reworded, scored against the kit's key. Run: `python eval/paraphrase.py`.
- `sweep.py`: the scenario question types asked about every claim in the database, checked against values from the database. Run: `python eval/sweep.py`.
- `contract.py`: the request shapes `tools/runner.py` can send (empty user, missing role, odd types, bad JSON) and role claims the records do not support, over HTTP. Run: `python eval/contract.py http://127.0.0.1:8000/ask`.
