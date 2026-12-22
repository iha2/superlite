import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))

import cloud_questions  # noqa: E402
import cloud_watch  # noqa: E402

QS = [{"header": "Color", "question": "Which?", "options": [{"label": "a"}, {"label": "b"}]},
      {"header": "Charts", "question": "Which?", "multi": True, "options": [{"label": "c"}, {"label": "d"}]}]
FENCE = "```superlite-questions\n" + json.dumps(QS, indent=2) + "\n```"


def test_strip_block_leaves_a_one_line_placeholder():
    text = f"Two things before I build.\n\n{FENCE}\n\nThanks."
    assert cloud_questions.strip_question_block(text) == \
        "Two things before I build.\n\n(2 questions \u2014 answer below)\n\nThanks."


def test_strip_block_handles_an_object_an_unclosed_fence_and_bad_json():
    obj = "```superlite-questions\n" + json.dumps({"questions": QS[:1]}) + "\n```"
    assert cloud_questions.strip_question_block(obj) == "(1 question \u2014 answer below)"
    assert cloud_questions.strip_question_block("hi\n```superlite-questions\n[{") == \
        "hi\n(questions \u2014 answer below)"
    plain = "```python\nx = 1\n```"
    assert cloud_questions.strip_question_block(plain) == plain


def test_feed_text_event_hides_the_raw_block():
    ev = {"kind": "text", "data": {"text": f"Two things.\n{FENCE}"}}
    out = cloud_watch.render(ev, color=False)
    assert "superlite-questions" not in out and '"header"' not in out
    assert out == "\u23fa Two things.\n  (2 questions \u2014 answer below)"
