"""Tests de l'aperçu des slides : composition d'image et édition d'un brouillon."""

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from reelgen.config import Config
from reelgen.render import compose_slide, render_slide_preview
from reelgen.script import ReelScript, Slide

try:
    from reelgen.webapp import Draft, apply_edits, render_previews

    FLASK_AVAILABLE = True
except ImportError:
    FLASK_AVAILABLE = False


def make_image(directory: Path, name: str, size=(800, 600)) -> Path:
    path = directory / name
    Image.new("RGB", size, (40, 60, 90)).save(path, "JPEG")
    return path


class TestCompositionSlide(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.source = make_image(self.tmp, "fond.jpg")

    def tearDown(self):
        self._tmp.cleanup()

    def test_taille_pleine_par_defaut(self):
        image = compose_slide(self.source, size=(1080, 1920), title="Titre")
        self.assertEqual(image.size, (1080, 1920))
        self.assertEqual(image.mode, "RGB")

    def test_reduction_a_la_largeur_demandee(self):
        image = compose_slide(self.source, size=(1080, 1920), width=360, title="Titre")
        self.assertEqual(image.size, (360, 640))

    def test_largeur_superieure_ignoree(self):
        image = compose_slide(self.source, size=(1080, 1920), width=4000, title="Titre")
        self.assertEqual(image.size, (1080, 1920))

    def test_le_texte_change_les_pixels(self):
        vide = compose_slide(self.source, size=(1080, 1920), width=270, title="")
        plein = compose_slide(self.source, size=(1080, 1920), width=270, title="Une actualité")
        self.assertNotEqual(vide.tobytes(), plein.tobytes())

    def test_titre_vide_ne_plante_pas(self):
        # Le filet d'accent n'a pas de hauteur : le rendu doit rester valide.
        image = compose_slide(self.source, size=(1080, 1920), width=200, title="")
        self.assertEqual(image.size, (200, 356))

    def test_ecriture_du_fichier(self):
        dest = render_slide_preview(
            self.source, self.tmp / "sous/dossier/slide.jpg", width=300, title="Titre"
        )
        self.assertTrue(dest.is_file())
        with Image.open(dest) as image:
            self.assertEqual(image.width, 300)


class TestMiseALEchelle(unittest.TestCase):
    """La mise en page suit la taille configurée, pas seulement 1080x1920."""

    KW = dict(title="Un titre d'actualité assez long pour tenir sur deux lignes",
              subtitle="Une précision", index=1, total=4, brand="MEDIA", kicker="ACTU")

    def test_le_texte_reste_dans_le_cadre(self):
        from reelgen.render import build_overlay

        for size in [(1080, 1920), (720, 1280), (540, 960)]:
            with self.subTest(size=size):
                layer = build_overlay(size=size, **self.KW)
                box = layer.getbbox()
                self.assertIsNotNone(box, "le calque ne doit pas être vide")
                left, top, right, bottom = box
                self.assertGreaterEqual(left, 0)
                self.assertGreaterEqual(top, 0)
                self.assertLessEqual(right, size[0])
                self.assertLessEqual(bottom, size[1])

    def test_le_bloc_de_texte_occupe_le_bas_du_cadre(self):
        from reelgen.render import build_overlay

        for size in [(1080, 1920), (720, 1280)]:
            with self.subTest(size=size):
                sans = build_overlay(size=size, title="", subtitle="", index=1, total=4)
                avec = build_overlay(size=size, **self.KW)
                # Le titre doit descendre plus bas que le simple voile de fond.
                self.assertGreater(_lowest_opaque_row(avec), _lowest_opaque_row(sans) - 1)
                self.assertNotEqual(sans.tobytes(), avec.tobytes())


def _lowest_opaque_row(layer) -> int:
    alpha = layer.getchannel("A")
    return alpha.getbbox()[3] if alpha.getbbox() else 0


@unittest.skipUnless(FLASK_AVAILABLE, "Flask n'est pas installé")
class TestEditionBrouillon(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        images = [make_image(self.tmp, f"p{i}.jpg") for i in range(3)]
        self.draft = Draft(
            id="test",
            directory=self.tmp,
            images=images,
            text="peu importe",
            cfg=Config(),
            options={"use_llm": False, "instructions": ""},
            script=ReelScript(
                slides=[
                    Slide("Un", "a", 3.0),
                    Slide("Deux", "b", 3.0),
                    Slide("Trois", "c", 3.0),
                ]
            ),
            slide_images=[0, 1, 2],
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_modification_des_textes(self):
        apply_edits(
            self.draft,
            {
                "title_0": "  Nouveau titre  ", "subtitle_0": "nouveau sous-titre",
                "title_1": "Deux", "title_2": "Trois",
            },
        )
        self.assertEqual(self.draft.script.slides[0].title, "Nouveau titre")
        self.assertEqual(self.draft.script.slides[0].subtitle, "nouveau sous-titre")

    def test_suppression(self):
        apply_edits(
            self.draft,
            {"title_0": "Un", "delete_1": "on", "title_1": "Deux", "title_2": "Trois"},
        )
        self.assertEqual([s.title for s in self.draft.script.slides], ["Un", "Trois"])
        self.assertEqual(self.draft.slide_images, [0, 2])

    def test_titre_vide_equivaut_a_une_suppression(self):
        apply_edits(self.draft, {"title_0": "Un", "title_1": "   ", "title_2": "Trois"})
        self.assertEqual([s.title for s in self.draft.script.slides], ["Un", "Trois"])

    def test_reordonnancement(self):
        apply_edits(
            self.draft,
            {
                "title_0": "Un", "position_0": "3",
                "title_1": "Deux", "position_1": "1",
                "title_2": "Trois", "position_2": "2",
            },
        )
        self.assertEqual([s.title for s in self.draft.script.slides], ["Deux", "Trois", "Un"])
        # Chaque slide garde l'image qui lui était associée.
        self.assertEqual(self.draft.slide_images, [1, 2, 0])

    def test_changement_d_image(self):
        apply_edits(self.draft, {"title_0": "Un", "image_0": "2", "title_1": "Deux", "title_2": "Trois"})
        self.assertEqual(self.draft.slide_images[0], 2)
        self.assertEqual(self.draft.image_for(0).name, "p2.jpg")

    def test_duree_plancher(self):
        apply_edits(self.draft, {"title_0": "Un", "duration_0": "0.1", "title_1": "Deux", "title_2": "Trois"})
        self.assertEqual(self.draft.script.slides[0].duration, 1.2)

    def test_tout_supprimer_est_refuse(self):
        with self.assertRaises(ValueError):
            apply_edits(self.draft, {f"delete_{i}": "on" for i in range(3)})

    def test_index_d_image_hors_bornes_reboucle(self):
        apply_edits(self.draft, {"title_0": "Un", "image_0": "7", "title_1": "Deux", "title_2": "Trois"})
        self.assertEqual(self.draft.slide_images[0], 1)  # 7 % 3

    def test_rendu_des_apercus_et_revision(self):
        render_previews(self.draft)
        previews = sorted((self.tmp / "preview").glob("slide_*.jpg"))
        self.assertEqual(len(previews), 3)
        self.assertEqual(self.draft.revision, 1)
        render_previews(self.draft)
        self.assertEqual(self.draft.revision, 2)

    def test_les_apercus_supprimes_ne_persistent_pas(self):
        render_previews(self.draft)
        apply_edits(self.draft, {"title_0": "Un", "delete_1": "on", "title_2": "Trois"})
        render_previews(self.draft)
        self.assertEqual(len(list((self.tmp / "preview").glob("slide_*.jpg"))), 2)


if __name__ == "__main__":
    unittest.main()
