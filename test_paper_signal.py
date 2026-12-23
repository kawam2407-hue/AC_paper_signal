import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import paper_signal as ps


def response(category=None):
    msg = dict(type="message", model="primary", content=[{"type": "text", "text": "要約"}],
               stop_reason="end_turn", usage={})
    if category:
        msg["model"] = "secondary"
        msg["usage"]["iterations"] = [{"type": "message"}, {"type": "fallback_message"}]
        msg["content"].insert(0, {"type": "fallback", "from": {"model": "primary"},
                                  "to": {"model": "secondary"},
                                  "trigger": {"type": "refusal", "category": category}})
    return msg


class SignalTests(unittest.TestCase):
    def test_categories(self):
        for category, expected in [(None, "none"), ("frontier_llm", "frontier"), ("other_area", "other")]:
            self.assertEqual(ps.classify(response(category), "primary")[0], expected)

    def test_no_new_trigger(self):
        msg = response("frontier_llm")
        msg["content"].pop(0)
        self.assertEqual(ps.classify(msg, "primary")[0], "unknown")
        msg = response("frontier_llm")
        msg["usage"].clear()
        self.assertEqual(ps.classify(msg, "primary")[0], "unknown")

    def test_unfinished_and_refused(self):
        msg = response()
        msg["stop_reason"] = "max_tokens"
        self.assertEqual(ps.classify(msg, "primary")[0], "unknown")
        msg.update(stop_reason="refusal", stop_details={"category": "frontier_llm"})
        self.assertEqual(ps.classify(msg, "primary")[0], "refusal")

    def test_misses_and_exclusions(self):
        rows = [dict(signal=s, label=l) for s, l in [
            ("frontier", "1"), ("frontier", ""), ("none", "1"), ("none", "0"),
            ("other", "1"), ("unknown", "0"), ("error", "0"), ("refusal", "1")]]
        self.assertEqual(ps.compare(rows), (1, 1, 1, 2))

    def test_confounding(self):
        with redirect_stdout(io.StringIO()) as output:
            ps.demo()
        self.assertIn("7/12", output.getvalue())
        self.assertIn("+0.0", output.getvalue())

    @patch.dict("os.environ", ANTHROPIC_API_KEY="fake")
    @patch("paper_signal.urlopen")
    def test_csv_and_network_failure(self, mock_open):
        mock_open.side_effect = [io.BytesIO(json.dumps(response("frontier_llm")).encode()),
                                 TimeoutError()]
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "input.csv"
            target = Path(tmp) / "output.csv"
            source.write_text("id,field,year,label,abstract\nA,X,2024,1,一件目\nB,X,2024,0,二件目\n",
                              encoding="utf-8")
            rows = ps.read_rows(source, False)
            with self.assertRaisesRegex(ValueError, "TimeoutError"):
                ps.collect(rows, target, "primary")
            saved = ps.read_rows(target, True)
            self.assertEqual([r["signal"] for r in saved], ["frontier", "error"])
            self.assertEqual(ps.compare(saved), (1, 1, 0, 0))
            for call, abstract in zip(mock_open.call_args_list, ["一件目", "二件目"]):
                data = json.loads(call.args[0].data)
                self.assertEqual(data["messages"], [{"role": "user", "content": ps.PROMPT + abstract}])
                self.assertEqual(data["fallbacks"], "default")
            with self.assertRaises(FileExistsError):
                ps.collect(rows, target, "primary")


if __name__ == "__main__":
    unittest.main()
