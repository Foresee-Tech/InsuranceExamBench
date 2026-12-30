"""Send the published questions to the model roster, one independent request per pair."""

import argparse
import hashlib
import json
import runpy
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from score import index, load_questions, prompt, read_answers, rows

LIMIT = 4096


def request(model, message, config):
    """Use the recorded API route unless a reader supplies their own gateway."""
    name = model["model_id"]
    provider, _, upstream = model["api"].partition(" + ")
    chat = [{"role": "user", "content": message}]
    if config.get("GATEWAY_URL"):
        provider, upstream = "gateway", ""
        name = config.get("MODEL_IDS", {}).get(name, name)
    if provider in ("gateway", "openrouter", "vercel"):
        url = {
            "gateway": config.get("GATEWAY_URL"),
            "openrouter": "https://openrouter.ai/api/v1/chat/completions",
            "vercel": "https://ai-gateway.vercel.sh/v1/chat/completions",
        }[provider]
        body = {"model": name, "messages": chat, "max_tokens": LIMIT}
        if upstream:
            body["providerOptions"] = {"gateway": {"only": [upstream]}}
        return provider, url, body
    if provider == "anthropic":
        return provider, "https://api.anthropic.com/v1/messages", {
            "model": name, "messages": chat, "max_tokens": LIMIT,
        }
    if provider == "openai":
        return provider, "https://api.openai.com/v1/responses", {
            "model": name, "input": chat, "max_output_tokens": LIMIT, "store": False,
        }
    if provider == "vertex":
        project = config.get("VERTEX_PROJECT")
        if not project:
            raise ValueError("Set VERTEX_PROJECT for Vertex AI, or supply GATEWAY_URL.")
        base = f"https://aiplatform.googleapis.com/v1/projects/{project}/locations/global/publishers"
        if name.startswith("meta/"):
            return provider, base + "/meta/v1/responses", {
                "model": name.removeprefix("meta/"), "input": message,
                "max_output_tokens": LIMIT, "store": False,
            }
        return provider, f"{base}/google/models/{name}:generateContent", {
            "contents": [{"role": "user", "parts": [{"text": message}]}],
            "generationConfig": {"maxOutputTokens": LIMIT},
        }
    raise ValueError(f"Unrecognized API route for {name}")


class ProviderError(Exception):
    """A diagnostic that contains no credentials or response content."""


def decode(provider, body, result):
    """Extract visible text only. Do not silently accept a different model release."""
    if result.get("error"):
        raise ProviderError("provider returned an error")
    if "contents" in body:
        version = result["modelVersion"]
        candidate = result["candidates"][0]
        parts = candidate.get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        stop = candidate["finishReason"]
    elif "input" in body:
        version = result["model"]
        stop = result["status"]
        if stop not in ("completed", "incomplete"):
            raise ProviderError("unsuccessful response")
        text = "".join(p["text"] for m in result["output"] if m["type"] == "message"
                       for p in m["content"] if p["type"] == "output_text")
    elif provider == "anthropic":
        version, stop = result["model"], result["stop_reason"]
        text = "".join(p["text"] for p in result["content"] if p["type"] == "text")
    else:
        version = result["model"]
        choice = result["choices"][0]
        stop = choice["finish_reason"]
        if choice.get("error") or stop in (None, "error"):
            raise ProviderError("failed completion")
        message = choice["message"]
        text = message.get("content") or ""
        if provider == "vercel":
            route = message["provider_metadata"]["gateway"]["routing"]
            if (route["finalProvider"] != body["providerOptions"]["gateway"]["only"][0]
                    or route["canonicalSlug"] != body["model"]
                    or route["originalModelId"] != body["model"] or route["modelAttemptCount"] != 1):
                raise ProviderError("unexpected Vercel model or route")
    if not isinstance(text, str) or not isinstance(stop, str) or not version:
        raise ProviderError("invalid response")
    return version, stop, text


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def post(provider, url, body, config):
    for attempt in range(4):
        headers = {"Content-Type": "application/json"}
        if provider == "anthropic":
            headers["anthropic-version"] = "2023-06-01"
        if "headers" in config:
            headers.update(config["headers"](provider))
        req = Request(url, data=json.dumps(body).encode(), headers=headers)
        try:
            with build_opener(NoRedirects).open(req, timeout=120) as response:
                return json.load(response)
        except HTTPError as exc:
            exc.close()
            if exc.code not in (408, 429, 500, 502, 503, 504, 529) or attempt == 3:
                raise ProviderError(f"HTTP {exc.code}") from None
        except (URLError, TimeoutError, ConnectionError):
            if attempt == 3:
                raise ProviderError("connection failed") from None
        time.sleep(2 ** (attempt + 1))


def prepare(model, q, config):
    provider, url, body = request(model, prompt(q), config)
    parsed = urlsplit(url)
    if not parsed.hostname or (parsed.scheme != "https" and not (
            parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1"))):
        raise ValueError("Use an HTTPS endpoint or a local HTTP proxy.")
    data = json.dumps([provider, url, body], sort_keys=True).encode()
    record = {"model_id": model["model_id"], "question_id": q["id"], "provider": provider,
              "request_sha256": hashlib.sha256(data).hexdigest()}
    return record, url, body


def ask(job, config):
    record, url, body = job
    name, provider = record["model_id"], record["provider"]
    result = post(provider, url, body, config)
    version, stop, text = decode(provider, body, result)
    expected = config.get("MODEL_IDS", {}).get(name, name) if provider == "gateway" else name
    if version != expected:
        raise ProviderError("response model differs from the requested release")
    return {**record, "version": version, "stop": stop, "response": text}


def select(items, ids, label):
    if not ids:
        return items
    unknown = set(ids) - items.keys()
    if unknown:
        raise ValueError(f"Unknown {label}: {sorted(unknown)}")
    return {k: items[k] for k in dict.fromkeys(ids)}


def run(models, questions, path, config, workers):
    saved = {}
    # Check the complete plan before sending any paid requests.
    if path.exists():
        for row in read_answers(path):
            saved[row["model_id"], row["question_id"]] = row["request_sha256"]
    if config.get("MODEL_IDS") and not config.get("GATEWAY_URL"):
        raise ValueError("MODEL_IDS applies only to a custom GATEWAY_URL.")
    plan = {}
    for name, model in models.items():
        plan[name] = []
        for qid, q in questions.items():
            job = prepare(model, q, config)
            if (name, qid) not in saved:
                plan[name].append(job)
            elif saved[name, qid] != job[0]["request_sha256"]:
                raise ValueError(f"Changed prompt or route for {name} {qid}. Use another output file.")

    path.parent.mkdir(parents=True, exist_ok=True)
    failed = 0
    with path.open("a", encoding="utf-8") as out, ThreadPoolExecutor(workers) as pool:
        def save(future, name, qid):
            try:
                row = future.result()
            except Exception as exc:
                # Third-party exception messages may contain credentials.
                error = str(exc) if isinstance(exc, ProviderError) else type(exc).__name__
                print(f"{name} {qid}: {error}", file=sys.stderr)
                return False
            print(json.dumps(row, ensure_ascii=False), file=out, flush=True)
            return True

        for name, todo in plan.items():
            if not todo:
                continue
            # Check availability with one real question before dispatching the rest.
            first = pool.submit(ask, todo[0], config)
            if not save(first, name, todo[0][0]["question_id"]):
                failed += len(todo)
                continue
            jobs = {pool.submit(ask, job, config): job[0]["question_id"] for job in todo[1:]}
            missing = sum(not save(f, name, jobs[f]) for f in as_completed(jobs))
            failed += missing
            print(f"{name}: {len(questions) - missing}/{len(questions)} saved", flush=True)
    if failed:
        raise SystemExit(f"{failed} requests missing. Resume with the same command.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="Trusted Python file with provider settings")
    parser.add_argument("--out", type=Path, help="JSONL file to create or resume")
    parser.add_argument("--model", action="append", help="Exact model ID (repeatable)")
    parser.add_argument("--question", action="append", help="Question ID (repeatable)")
    parser.add_argument("--workers", type=int, choices=range(1, 33), default=4)
    parser.add_argument("--dry-run", action="store_true", help="Count requests without loading credentials")
    args = parser.parse_args()
    try:
        models = select(index(rows("scores.csv"), "model_id"), args.model, "model")
        questions = select(load_questions(), args.question, "question")
        print(f"Models: {len(models)} | Questions: {len(questions)} | "
              f"Requests before retries or resume: {len(models) * len(questions):,}", flush=True)
        if args.dry_run:
            return
        if not args.out:
            parser.error("Specify --out or --dry-run.")
        config = runpy.run_path(str(args.config)) if args.config else {}
        run(models, questions, args.out, config, args.workers)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
