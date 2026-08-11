import re
import unittest
from pathlib import Path

from reelgen.render import hex_to_rgb, load_font, wrap_text
from reelgen.script import ReelScript, Slide
from reelgen.video import _video_chain, pair_images, total_duration


class TestAppariementImages(unittest.TestCase):
    def test_boucle_si_moins_d_images_que_de_slides(self):
        paires = pair_images(["a.jpg", "b.jpg"], 5)
        self.assertEqual([p.name for p in paires], ["a.jpg", "b.jpg", "a.jpg", "b.jpg", "a.jpg"])

    def test_liste_vide_leve(self):
        with self.assertRaises(ValueError):
            pair_images([], 3)

    def test_retourne_des_paths(self):
        self.assertIsInstance(pair_images(["a.jpg"], 1)[0], Path)


class TestDuree(unittest.TestCase):
    def test_les_transitions_raccourcissent_la_video(self):
        # 3 clips de 4 s avec 0,5 s de recouvrement deux fois → 12 - 1 = 11
        self.assertAlmostEqual(total_duration([4.0, 4.0, 4.0], 0.5), 11.0)

    def test_sans_transition(self):
        self.assertAlmostEqual(total_duration([4.0, 4.0, 4.0], 0.0), 12.0)

    def test_clip_unique(self):
        self.assertAlmostEqual(total_duration([3.5], 0.5), 3.5)

    def test_duree_de_slide_heritee_de_la_config(self):
        # Une slide sans durée explicite vaut 0 : c'est la config qui tranche.
        self.assertEqual(Slide("titre").duration, 0.0)
        self.assertEqual(ReelScript(slides=[Slide("titre")]).duration, 0.0)


class TestChaineFiltre(unittest.TestCase):
    def test_un_seul_clip(self):
        self.assertEqual(_video_chain([3.0], 0.5), "[0:v]null[v]")

    def test_concat_sans_transition(self):
        chain = _video_chain([3.0, 3.0], 0.0)
        self.assertIn("concat=n=2:v=1:a=0[v]", chain)

    def test_offsets_xfade_cumulatifs(self):
        chain = _video_chain([4.0, 4.0, 4.0], 1.0)
        offsets = [float(m) for m in re.findall(r"offset=([0-9.]+)", chain)]
        # 1er raccord à 4-1=3 s, 2e à (4+4-1)-1=6 s
        self.assertEqual(offsets, [3.0, 6.0])

    def test_derniere_sortie_etiquetee_v(self):
        self.assertTrue(_video_chain([2.0, 2.0, 2.0], 0.4).endswith("[v]"))


class TestRendu(unittest.TestCase):
    def test_hex_to_rgb(self):
        self.assertEqual(hex_to_rgb("#E8464A"), (232, 70, 74))
        self.assertEqual(hex_to_rgb("fff"), (255, 255, 255))

    def test_hex_invalide_donne_la_couleur_par_defaut(self):
        self.assertEqual(hex_to_rgb("pas-une-couleur"), (232, 70, 74))

    def test_wrap_text_coupe_sur_la_largeur(self):
        font = load_font([], 20)
        lignes = wrap_text("mot " * 40, font, max_width=200)
        self.assertGreater(len(lignes), 1)
        self.assertTrue(all(font.getlength(l) <= 200 or " " not in l for l in lignes))

    def test_wrap_text_vide(self):
        self.assertEqual(wrap_text("   ", load_font([], 20), 500), [])


if __name__ == "__main__":
    unittest.main()
