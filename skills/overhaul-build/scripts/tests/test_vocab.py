"""vocab.py: the controlled vocabulary, its validation and query expansion (function-tags plan section 2, TG3)."""
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import index_api  # noqa: E402
import vocab  # noqa: E402
from vocab import Via  # noqa: E402

CATEGORIES = {"geometry", "math", "solver", "io", "ui", "storage", "network", "test", "parse", "text", "error",
              "config", "cli", "concurrency", "process", "time", "security", "logging", "vcs", "build", "memory",
              "audio", "image", "render"}
SMALL = """
[shape]
label = "shape"
synonyms = ["form"]
narrower = ["shape.turn"]

[shape.turn]
label = "turn"
synonyms = ["twist"]
"""


def small(text=SMALL, extension=None):
    return vocab.build(tomllib.loads(text), tomllib.loads(extension) if extension else None)


def refused(case, text, extension=None):
    with case.assertRaises(vocab.VocabError) as e:
        small(text, extension)
    return str(e.exception)


class BaseExpansion(unittest.TestCase):
    def setUp(self):
        self.v = vocab.load()

    def test_rotate_expands_to_spin(self):
        hit = vocab.expand(["rotate"], self.v).hits["spin"]
        self.assertEqual((hit.weight, hit.via, hit.concept), (1.0, Via.SYNONYM, "math.transform.rotate"))

    def test_spin_expands_back_to_rotate(self):
        self.assertEqual(vocab.expand(["spin"], self.v).hits["rotate"].via, Via.SYNONYM)

    def test_transform_reaches_rotate_narrower(self):
        hit = vocab.expand(["transform"], self.v).hits["rotate"]
        self.assertEqual((hit.weight, hit.via, hit.concept), (0.7, Via.NARROWER, "math.transform.rotate"))

    def test_rotate_reaches_transform_broader(self):
        hit = vocab.expand(["rotate"], self.v).hits["transform"]
        self.assertEqual((hit.weight, hit.via, hit.concept), (0.4, Via.BROADER, "math.transform"))

    def test_a_tag_is_reached_by_any_of_its_words_at_the_best_weight(self):
        e = vocab.expand(["rotate"], self.v)
        for tag, want in (("math.transform.rotate", 1.0), ("math.transform", 0.4), ("spin axis", 1.0),
                          ("transform chain", 0.4), ("wall opening", 0.0)):
            self.assertEqual(vocab.reach(tag, e, self.v), want, tag)

    def test_typed_word_kept_at_full_weight(self):
        hit = vocab.expand(["rotate"], self.v).hits["rotate"]
        self.assertEqual((hit.weight, hit.via), (1.0, Via.TYPED))

    def test_unknown_word_comes_back_in_gaps(self):
        got = vocab.expand(["zqxvw", "rotate", "zqxvw"], self.v)
        self.assertEqual(got.gaps, ("zqxvw",))
        self.assertEqual((got.hits["zqxvw"].weight, got.hits["zqxvw"].via, got.hits["zqxvw"].concept),
                         (1.0, Via.TYPED, None))

    def test_a_word_reaches_its_own_forms_below_the_typed_word(self):
        for word, form in (("hanging", "hang"), ("hang", "hanging"), ("trim", "trimming"), ("trimming", "trim"),
                           ("bake", "baking"), ("baked", "bake"), ("filling", "fill"), ("folded", "folding")):
            with self.subTest(word=word):
                self.assertIn(form, vocab.word_forms(word))
                self.assertNotIn(word, vocab.word_forms(word))
        hit = vocab.expand(["hanging"], self.v).hits["hang"]
        self.assertEqual((hit.weight, hit.via, hit.concept), (0.9, Via.FORM, None))
        self.assertNotIn("r", vocab.word_forms("ring"))  # the ending is the word
        self.assertNotIn("str", vocab.word_forms("string"))

    def test_plan_examples_hold(self):
        for cid, terms in {"math.transform.rotate": {"rotate", "spin", "turn", "revolve"},
                           "io.file.save": {"save", "write", "persist", "store", "export"},
                           "ui.history.undo": {"undo", "revert", "rollback", "history"},
                           "solver.constraint": {"constraint", "solve", "satisfy", "dof"}}.items():
            self.assertLessEqual(terms, set(self.v.concepts[cid].terms), cid)


class BaseFile(unittest.TestCase):
    """The shipped base vocabulary: section 2's categories, each with at least 10 concepts and their synonyms."""

    def setUp(self):
        self.v = vocab.load()

    def test_categories_are_the_plan_list(self):
        self.assertEqual(set(self.v.categories), CATEGORIES)

    def test_each_category_has_ten_concepts_with_synonyms(self):
        for cat in CATEGORIES:
            below = self.v.below(cat)
            self.assertGreaterEqual(len(below), 10, cat)
            for cid in below:
                self.assertTrue(self.v.concepts[cid].synonyms, f"{cid} has no synonyms")

    def test_every_term_maps_to_exactly_one_search_word(self):
        for c in self.v.concepts.values():
            for t in c.terms:
                got = index_api.words(t)
                self.assertEqual(len(got), 1, f"{c.id}: {t!r} -> {got}")
                self.assertIn(got[0], c.words, c.id)
                self.assertIn(c.id, self.v.by_term[got[0]])

    def test_terms_kept_as_written(self):
        self.assertEqual(self.v.concepts["math.calculus"].label, "calculus")
        self.assertIn("vertices", self.v.concepts["geometry.point"].synonyms)
        self.assertEqual(vocab.expand(["vertex"], self.v).hits["coordinate"].via, Via.SYNONYM)
        self.assertEqual(vocab.expand(index_api.words("dependencies"), self.v).hits["vendor"].via, Via.SYNONYM)


class Validation(unittest.TestCase):
    def test_small_vocabulary_loads(self):
        v = small()
        self.assertEqual(v.categories, ("shape",))
        self.assertEqual(v.concepts["shape"].narrower, ("shape.turn",))

    def test_cycle_refused(self):
        msg = refused(self, SMALL + 'narrower = ["shape"]\n')
        self.assertIn("cycle", msg)
        self.assertIn("shape.turn", msg)

    def test_shared_term_refused(self):
        text = SMALL.replace('narrower = ["shape.turn"]', 'narrower = ["shape.turn", "shape.bend"]')
        msg = refused(self, text + '\n[shape.bend]\nlabel = "bend"\nsynonyms = ["twist"]\n')
        self.assertIn("'twist'", msg)
        self.assertIn("shape.bend", msg)
        self.assertIn("shape.turn", msg)

    def test_shared_term_listed_passes(self):
        text = SMALL.replace('narrower = ["shape.turn"]', 'narrower = ["shape.turn", "shape.bend"]')
        v = small(text + '\n[shape.bend]\nlabel = "bend"\nsynonyms = ["twist"]\nshared = ["twist"]\n')
        self.assertEqual(v.by_term["twist"], ("shape.bend", "shape.turn"))
        hits = vocab.expand(["twist"], v).hits
        self.assertEqual((hits["bend"].via, hits["turn"].via), (Via.SYNONYM, Via.SYNONYM))

    def test_stale_shared_refused(self):
        self.assertIn("shared", refused(self, SMALL + 'shared = ["twist"]\n'))

    def test_missing_narrower_refused(self):
        self.assertIn("shape.gone", refused(self, SMALL + 'narrower = ["shape.gone"]\n'))

    def test_unreachable_concept_refused(self):
        msg = refused(self, SMALL + '\n[shape.lost]\nlabel = "lost"\nsynonyms = ["stray"]\n')
        self.assertIn("shape.lost", msg)
        self.assertIn("reachable", msg)

    def test_term_not_one_word_refused(self):
        self.assertIn("one search word", refused(self, SMALL.replace('["twist"]', '["roll back"]')))
        self.assertIn("one search word", refused(self, SMALL.replace('["twist"]', '["new"]')))

    def test_missing_label_refused(self):
        self.assertIn("label", refused(self, SMALL.replace('label = "turn"\n', "")))

    def test_unknown_key_refused(self):
        self.assertIn("broader", refused(self, SMALL + 'broader = ["shape"]\n'))

    def test_bad_id_segment_refused(self):
        self.assertIn("shape.Turn", refused(self, SMALL.replace("shape.turn", "shape.Turn")))


class Extension(unittest.TestCase):
    def test_extension_renaming_base_id_refused(self):
        msg = refused(self, SMALL, '[shape.turn]\nlabel = "twirl"\n')
        self.assertIn("shape.turn", msg)
        self.assertIn("renames", msg)

    def test_extension_adds_synonyms_and_concepts(self):
        v = small(extension='[shape]\nnarrower = ["shape.fold"]\n[shape.turn]\nsynonyms = ["swivel"]\n'
                            '[shape.fold]\nlabel = "fold"\nsynonyms = ["crease"]\n')
        self.assertEqual(v.concepts["shape.turn"].synonyms, ("swivel", "twist"))
        self.assertEqual(vocab.expand(["crease"], v).hits["shape"].via, Via.BROADER)

    def test_duplicate_id_refused(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "spec").mkdir()
            (Path(d) / "spec" / "vocabulary.toml").write_text(
                '[shape]\nlabel = "shape"\n[shape]\nlabel = "form"\n', encoding="utf-8")
            with self.assertRaises(vocab.VocabError) as e:
                vocab.load(d)
            self.assertIn("vocabulary.toml", str(e.exception))

    def test_extension_file_read_from_repo(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "spec").mkdir()
            (Path(d) / "spec" / "vocabulary.toml").write_text(
                '[math.transform.rotate]\nsynonyms = ["twirl"]\n', encoding="utf-8")
            v = vocab.load(d)
            self.assertEqual(vocab.expand(["twirl"], v).hits["spin"].via, Via.SYNONYM)
            self.assertNotEqual(v.hash, vocab.load().hash)


class Hash(unittest.TestCase):
    def test_hash_stable_and_order_free(self):
        a = small()
        b = small(SMALL.replace('synonyms = ["twist"]', 'synonyms = ["twist", "pivot"]'))
        c = small(SMALL.replace('synonyms = ["twist"]', 'synonyms = ["pivot", "twist"]'))
        self.assertEqual(a.hash, small().hash)
        self.assertNotEqual(a.hash, b.hash)
        self.assertEqual(b.hash, c.hash)

    def test_vocab_hash_is_the_loaded_hash(self):
        self.assertEqual(vocab.vocab_hash(), vocab.load().hash)
        self.assertEqual(len(vocab.vocab_hash()), 64)


if __name__ == "__main__":
    unittest.main()
