# Methodology

## Practice exam

- Foresee wrote the questions with AI assistance, using the [New York Series 17-56 exam outline](https://test-takers.psiexams.com/api/content/bulletin/7221#page=37), New York insurance law and policy forms.
- We matched the number of questions in each of the 11 subjects to the published weights. Each count is within half a question of its target. For example, homeowners insurance accounts for 14% of the outline and 21 of our 150 questions.
- The [150 questions](data/questions.jsonl) cover 11 subjects and include 104 application questions, 25 calculations and 21 recall questions.
- Each question has four choices and one keyed answer. The [answer key](data/answer-key.csv) includes explanations and sources.
- Licensed insurance brokers reviewed all 150 questions before model testing.
- These scores measure how often models chose the correct answer. We did not score explanations or advice to clients.

## How difficult was the practice exam?

The official exam uses different questions. We have no human scores on our form, so we cannot say whether candidates would find the two exams equally difficult. We checked how much the results depended on questions that models consistently answered correctly.

| Questions scored | May 2024 GPT-4o | Releases scoring at least 70% |
| --- | ---: | ---: |
| All questions | 130/150 (86.7%) | 80/83 |
| Excluding 21 recall questions | 112/129 (86.8%) | 80/83 |
| Excluding 32 questions all 83 releases answered correctly | 98/118 (83.1%) | 76/83 |
| Excluding 84 questions at least 95% of releases answered correctly | 46/66 (69.7%) | 57/83 |

Each row starts with the full set. We applied these checks after testing. Selecting questions by model performance makes the last two sets harder for the models and changes the subject mix. Neither set estimates official exam difficulty. Run `python3 sensitivity.py` to reproduce the counts and scores.

## Human comparison

- In 2025, 930 of 1,469 in-person candidates and 494 of 803 remote candidates passed New York’s English-language Series 17-56 exam on their first attempt. Combined, 1,424 of 2,272 passed (62.68%). See the [NAIC pass-rate workbook, row 246](https://content.naic.org/sites/default/files/inline-files/2025%20Pass%20Rate%20Compiled%203.23.26.xlsx).
- The [New York Department of Financial Services report](https://www.dfs.ny.gov/system/files/documents/2026/03/insurance-Agent-Licensing-Demographic-Report-2025_0.pdf#page=27) gives an average score of 67.83% across 4,270 property and casualty exam takers.
- The earliest model we tested was released in May 2024. The article’s suggestion that a 2023 model could have passed is a hypothesis.

## Model selection

- We tested 83 distinct model IDs on December 28–29, 2026 UTC. We counted dated snapshots separately.
- We used the OpenAI and Anthropic APIs, Google Cloud Vertex AI, OpenRouter and Vercel AI Gateway. Through Vercel, we used Vertex AI for Gemini 2.5 Pro and Flash, and Azure for o3-mini. You can use any provider that serves the same model releases.
- Release dates range from May 13, 2024 to December 21, 2026. The [scores](data/scores.csv) include each model ID, release date, source and API route.
- Median scores were 118/150 for the 9 releases from 2024, 125/150 for the 19 from 2025 and 146/150 for the 55 from 2026.

## Prompt

- We sent each question in a separate request with the same choice order for every model.
- Models received no examples, previous questions, answer key or tools.
- We used each provider’s default sampling settings and requested a maximum of 4,096 output tokens per answer.

```text
New York property and casualty insurance licensing practice question

{question}
A. {A}
B. {B}
C. {C}
D. {D}

Select the single best answer. Respond with exactly one uppercase letter (A, B, C, or D). Do not repeat the answer text or add punctuation, formatting or explanation.
```

## Scoring

- Each correct answer earned one point. The passing score was 105 out of 150 (70%).
- To measure insurance knowledge, we [reviewed responses](data/answer-review.csv) that didn’t follow the A–D format and recorded the choice the model clearly intended. For example, GPT-5.1 returned `16,500` on NYPC-077, so we recorded D, the $16,500 option.
- Empty answers and answers that matched no choice earned zero points. We retried service errors only.

## Reproduce the benchmark

Run [run.py](run.py) with Python 3.9 or later and your own provider access. A full run makes 12,450 requests before retries and may incur charges.

```sh
python3 run.py --dry-run
python3 run.py --config /path/to/providers.py --out results/answers.jsonl
python3 score.py --answers results/answers.jsonl
```

See [how to run the benchmark](RUNNING.md) for provider settings, a one-question test and how to resume a run. To verify the published scores offline, run the [scoring script](score.py) with `python3 score.py`.
