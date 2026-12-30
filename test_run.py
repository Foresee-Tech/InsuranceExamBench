"""Offline checks for provider routing, resumable runs and scoring."""

import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import run
import score


class BenchmarkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = score.index(score.rows("scores.csv"), "model_id")
        cls.questions = score.load_questions()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "answers.jsonl"

    def test_roster(self):
        self.assertEqual(len(self.models), 83)
        self.assertEqual(len(self.questions), 150)
        q = self.questions["NYPC-077"]
        for name, model in self.models.items():
            with self.subTest(model=name):
                record, url, body = run.prepare(model, q, {"VERTEX_PROJECT": "example"})
                self.assertEqual(record["model_id"], name)
                self.assertTrue(url.startswith("https://"))
                self.assertNotIn("answer", body)
                self.assertNotIn("tools", body)
                self.assertEqual(json.dumps(body, ensure_ascii=False).count(q["question"]), 1)
                if record["provider"] == "vercel":
                    target = "azure" if name == "openai/o3-mini" else "vertex"
                    self.assertEqual(body["providerOptions"]["gateway"]["only"], [target])

    def test_gateway(self):
        name = "openai/gpt-4o-2024-05-13"
        config = {"GATEWAY_URL": "https://example.org/chat/completions",
                  "MODEL_IDS": {name: "snapshot"}, "headers": lambda route: {"X-Test": route}}
        job = run.prepare(self.models[name], self.questions["NYPC-077"], config)
        answer = {
            "model": "snapshot",
            "choices": [{"finish_reason": "stop", "message": {"content": "16,500"}}],
        }
        with patch("run.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(json.dumps(answer).encode())
            result = run.ask(job, config)
            req = opener.return_value.open.call_args.args[0]
            self.assertEqual(req.get_header("X-test"), "gateway")
            self.assertEqual(json.loads(req.data)["model"], "snapshot")
            self.assertEqual(result["response"], "16,500")
            self.assertEqual(result["model_id"], name)
        with patch("run.post", return_value={**answer, "model": "replacement"}):
            with self.assertRaises(run.ProviderError):
                run.ask(job, config)

    def test_resume(self):
        name = "gpt-5.1-2025-11-13"
        models = {name: self.models[name]}

        def respond(provider, url, body, config):
            text = "A" if "Coverage E" not in body["input"][0]["content"] else "16,500"
            return {"model": name, "status": "completed", "output": [
                {"type": "message", "content": [{"type": "output_text", "text": text}]}]}

        with patch("run.post", side_effect=respond) as post, redirect_stdout(io.StringIO()):
            run.run(models, {"NYPC-077": self.questions["NYPC-077"]}, self.out, {}, 1)
            run.run(models, self.questions, self.out, {}, 3)
            run.run(models, self.questions, self.out, {}, 3)
            self.assertEqual(post.call_count, 150)
            changed = {"NYPC-077": dict(self.questions["NYPC-077"], question="Changed?")}
            with self.assertRaises(ValueError):
                run.run(models, changed, self.out, {}, 1)
            self.assertEqual(post.call_count, 150)
        self.assertEqual(len(list(score.read_answers(self.out))), 150)

    def test_unavailable_model_does_not_block_another(self):
        names = ["claude-fable-5", "gpt-5.1-2025-11-13"]
        questions = run.select(self.questions, ["NYPC-001", "NYPC-002"], "question")
        reply = {"model": names[1], "status": "incomplete", "output": []}
        with patch("run.post", side_effect=[run.ProviderError("unavailable"), reply, reply]), \
                redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit):
                run.run(run.select(self.models, names, "model"), questions, self.out, {}, 1)
        answers = list(score.read_answers(self.out))
        self.assertEqual([a["model_id"] for a in answers], [names[1], names[1]])
        self.assertEqual([a["response"] for a in answers], ["", ""])

    def test_interpretation_and_manual_review(self):
        q = self.questions["NYPC-077"]
        self.assertEqual(score.interpret("16,500", q), "D")
        self.assertEqual(score.interpret("The answer is A.", q), "A")
        self.assertEqual(score.interpret("", q), "")
        self.assertIsNone(score.interpret("16,500%", q))
        self.assertIsNone(score.interpret("A or B", q))
        model = "gpt-5.1-2025-11-13"
        answers = list(score.rows("answer-key.csv"))
        with self.out.open("w") as f:
            for i, item in enumerate(answers):
                print(json.dumps({"model_id": model, "question_id": item["id"], "version": model,
                                  "provider": "openai", "stop": "completed", "request_sha256": "stub",
                                  "response": item["answer"] if i else "My choice is B."}), file=f)
        review = self.out.with_suffix(".csv")
        with redirect_stdout(io.StringIO()) as result:
            score.grade_run(self.out, self.questions, review)
        self.assertIn("1 awaiting review", result.getvalue())
        with review.open(newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[1], [model, "NYPC-001", ""])
        rows[1][2] = "B"
        with review.open("w", newline="") as f:
            csv.writer(f).writerows(rows)
        with redirect_stdout(io.StringIO()) as result:
            score.grade_run(self.out, self.questions, review)
        self.assertIn("150/150", result.getvalue())


if __name__ == "__main__":
    unittest.main()
