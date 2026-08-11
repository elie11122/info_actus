import unittest

from reelgen.script import (
    MAX_CAPTION_CHARS,
    ReelScript,
    Slide,
    clean_hashtag,
    heuristic_script,
    normalize_hashtags,
    split_sentences,
)

TEXTE = (
    "Le conseil municipal a voté la piétonnisation du centre. "
    "La mesure concerne quatorze rues, soit 3,2 kilomètres de voirie. "
    "Les livraisons restent autorisées le matin. "
    "Un premier bilan est prévu pour janvier."
)


class TestDecoupage(unittest.TestCase):
    def test_split_sentences(self):
        self.assertEqual(len(split_sentences(TEXTE)), 4)

    def test_split_sentences_texte_vide(self):
        self.assertEqual(split_sentences("   \n "), [])

    def test_abreviations_ne_coupent_pas(self):
        phrases = split_sentences("M. Dupont a parlé. Il est parti.")
        self.assertEqual(phrases, ["M. Dupont a parlé.", "Il est parti."])


class TestHashtags(unittest.TestCase):
    def test_accents_et_ponctuation_retires(self):
        self.assertEqual(clean_hashtag("#Élection-Municipale !"), "#electionmunicipale")

    def test_doublons_et_limite(self):
        tags = normalize_hashtags(["#actu", "actu", "#Info", "#news"], limit=2)
        self.assertEqual(tags, ["#actu", "#info"])

    def test_entree_vide_ignoree(self):
        self.assertEqual(normalize_hashtags(["###", "  ", None]), [])


class TestHeuristique(unittest.TestCase):
    def test_produit_des_slides(self):
        script = heuristic_script(TEXTE, max_slides=4, hashtag_count=6)
        self.assertEqual(len(script.slides), 4)
        self.assertTrue(all(s.title for s in script.slides))
        self.assertEqual(script.source, "heuristic")

    def test_respecte_le_maximum_de_slides(self):
        script = heuristic_script(TEXTE, max_slides=2)
        self.assertEqual(len(script.slides), 2)

    def test_texte_vide_leve(self):
        with self.assertRaises(Exception):
            heuristic_script("")


class TestLegende(unittest.TestCase):
    def test_hashtags_ajoutes(self):
        script = ReelScript(
            slides=[Slide("Titre")], caption="Une phrase.", hashtags=["#actu", "#info"]
        )
        self.assertIn("#actu #info", script.full_caption())

    def test_troncature_a_la_limite_instagram(self):
        script = ReelScript(
            slides=[Slide("Titre")], caption="x" * 3000, hashtags=["#actu"]
        )
        self.assertLessEqual(len(script.full_caption()), MAX_CAPTION_CHARS)

    def test_duree_totale(self):
        script = ReelScript(slides=[Slide("A", duration=3.0), Slide("B", duration=2.0)])
        self.assertAlmostEqual(script.duration, 5.0)


if __name__ == "__main__":
    unittest.main()
