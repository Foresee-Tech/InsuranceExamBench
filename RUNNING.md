# Run the benchmark

Use Python 3.9 or later from the repository root. The scripts use the standard library. A full run sends 150 questions to each of 83 model IDs. Providers may charge for requests, including retries.

## Choose providers

Use a trusted local Python file for settings. The examples call it `providers.py`. Keep that file and new responses out of version control.

- **Original routes.** The `api` column in [scores.csv](data/scores.csv) selects the provider. Set `VERTEX_PROJECT` to your project ID for the direct Vertex AI calls.
- **Your gateway.** Set `GATEWAY_URL` to a complete chat completions URL. The gateway receives the same model IDs by default. Use a `MODEL_IDS` dictionary to translate a roster ID to your provider’s name for the same release.
- **Access.** If your service needs request headers, define `headers(provider)` to return a dictionary using your existing setup. The runner calls it before each request. The provider is `openai`, `anthropic`, `vertex`, `openrouter`, `vercel` or `gateway`. The function can omit credentials when the host handles access.

For example, a gateway that serves the May 2024 GPT-4o snapshot under a shorter ID could use these settings.

```python
GATEWAY_URL = "https://your-gateway.example/v1/chat/completions"
MODEL_IDS = {"openai/gpt-4o-2024-05-13": "gpt-4o-2024-05-13"}
```

## Start with one question

```sh
python3 run.py --dry-run
python3 run.py --config providers.py --out results/answers.jsonl --model openai/gpt-4o-2024-05-13 --question NYPC-077
```

The dry run counts requests without contacting a provider. The second command makes one request. Repeat `--model` or `--question` to choose a subset.

## Run all releases

```sh
python3 run.py --config providers.py --out results/answers.jsonl
```

The runner sends one user message per request, using the [published prompt](METHODOLOGY.md#prompt). It records the roster ID, question ID, provider, reported model version, stop reason and original response text. Each line also includes a request fingerprint. Use `--workers 1` to send requests serially.

Repeat the command to resume. Completed requests count once, including empty answers. Use a new output file for a new trial or a changed prompt or route. Use one process per output file.

Some historical releases may be unavailable. If the first request for a model fails, the runner proceeds to the next model. It reports missing requests and exits with a nonzero status. It rejects a different reported model ID, so check any aliases against the provider’s release information.

## Score new answers

```sh
python3 score.py --answers results/answers.jsonl --review results/review.csv
```

The scorer accepts a clear letter or a unique matching option, including a bare number. Empty responses earn zero. If any responses need interpretation, the first run creates a review CSV. Read each response alongside its question and enter the intended letter, or `-` for no identifiable choice. Use `python3 score.py --prompt NYPC-077` to inspect a question. Run the same scoring command again. Keep the review CSV specific to that run.

A release receives a score only after all 150 responses are present and all review decisions are complete. Use `python3 score.py` without arguments to check the published results offline.
