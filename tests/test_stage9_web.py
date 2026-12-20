import unittest, tempfile
from pathlib import Path
from local_eval.stage9_review import stage9_view
from local_eval.web import env, PAGES
from local_eval.frozen import publish


class Panel(unittest.TestCase):
    def test_visibility(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            self.assertEqual(stage9_view({}, root)["status"], "pending")
            d = root / "stage9"
            d.mkdir(mode=0o700)
            publish(
                "cases",
                {
                    "1": dict(
                        outputs=dict(X=[], Y=[], Z=[]),
                        sources=[],
                        title="<script>",
                        checks=[],
                        included=True,
                    )
                },
                d,
            )
            q = dict(case="1", pair="BC")
            v = stage9_view(q, root)
            self.assertNotIn("usage", v)
            html = env.get_template("stage9.html").render(
                **v,
                pages=PAGES,
                page="stage9",
                pin=dict(id="x", data=dict(cutoff=None)),
                rows=[],
                q=q,
            )
            self.assertIn("&lt;script&gt;", html)
            self.assertNotIn("pair=BC", html)
            self.assertNotIn("USD", html)
