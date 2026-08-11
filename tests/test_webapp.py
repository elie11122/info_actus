"""Tests de l'interface web (client de test Flask, aucun serveur lancé)."""

import io
import shutil
import tempfile
import unittest
from pathlib import Path

try:
    from reelgen.webapp import JobStore, config_from_form, create_app, save_uploads
    from reelgen.config import Config

    FLASK_AVAILABLE = True
except ImportError:  # Flask non installé : ces tests ne s'appliquent pas
    FLASK_AVAILABLE = False


def png_bytes() -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (10, 20, 30)).save(buffer, "PNG")
    return buffer.getvalue()


@unittest.skipUnless(FLASK_AVAILABLE, "Flask n'est pas installé")
class TestRoutes(unittest.TestCase):
    def setUp(self):
        self.workdir = tempfile.mkdtemp()
        self.app = create_app(workdir=self.workdir)
        self.client = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_formulaire_accessible(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Nouveau reel", response.get_data(as_text=True))

    def test_sans_image_le_job_part_en_erreur(self):
        response = self.client.post("/jobs", data={"text": "Une phrase."}, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Aucune image", response.get_data(as_text=True))

    def test_sans_texte_le_job_part_en_erreur(self):
        response = self.client.post(
            "/jobs",
            data={"images": (io.BytesIO(png_bytes()), "photo.png"), "text": "   "},
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        # L'apostrophe est échappée en HTML dans le gabarit.
        self.assertIn("texte d&#39;actualité est vide", response.get_data(as_text=True))

    def test_job_inconnu_404(self):
        self.assertEqual(self.client.get("/jobs/inexistant").status_code, 404)
        self.assertEqual(self.client.get("/api/jobs/inexistant").status_code, 404)

    def test_pas_d_evasion_de_chemin_sur_les_artefacts(self):
        outside = Path(self.workdir).parent / "secret.mp4"
        outside.write_bytes(b"x")
        try:
            for suspect in ("../secret", "..%2Fsecret", "....//secret"):
                self.assertEqual(self.client.get(f"/jobs/{suspect}/video").status_code, 404)
        finally:
            outside.unlink(missing_ok=True)


@unittest.skipUnless(FLASK_AVAILABLE, "Flask n'est pas installé")
class TestJeton(unittest.TestCase):
    def test_acces_refuse_sans_jeton(self):
        app = create_app(workdir=tempfile.mkdtemp(), token="secret")
        client = app.test_client()
        self.assertEqual(client.get("/").status_code, 302)
        self.assertIn("/login", client.get("/").headers["Location"])

    def test_jeton_correct_ouvre_la_session(self):
        app = create_app(workdir=tempfile.mkdtemp(), token="secret")
        client = app.test_client()
        client.post("/login", data={"token": "secret"})
        self.assertEqual(client.get("/").status_code, 200)

    def test_jeton_incorrect_refuse(self):
        app = create_app(workdir=tempfile.mkdtemp(), token="secret")
        client = app.test_client()
        response = client.post("/login", data={"token": "faux"}, follow_redirects=True)
        self.assertIn("Jeton incorrect", response.get_data(as_text=True))
        self.assertEqual(client.get("/").status_code, 302)


@unittest.skipUnless(FLASK_AVAILABLE, "Flask n'est pas installé")
class TestFormulaire(unittest.TestCase):
    def test_valeurs_appliquees_a_la_config(self):
        cfg = Config()
        config_from_form(
            cfg,
            {
                "slide_duration": "2.5",
                "transition": "0.2",
                "slides": "4",
                "brand": " Mon Média ",
                "kicker": "ALERTE",
                "accent": "#00AAFF",
                "effort": "high",
            },
        )
        self.assertEqual(cfg.video.slide_duration, 2.5)
        self.assertEqual(cfg.video.transition, 0.2)
        self.assertEqual(cfg.script.max_slides, 4)
        self.assertEqual(cfg.brand.name, "Mon Média")
        self.assertEqual(cfg.brand.accent, "#00AAFF")
        self.assertEqual(cfg.script.effort, "high")

    def test_valeurs_invalides_conservent_les_defauts(self):
        cfg = Config()
        config_from_form(cfg, {"slide_duration": "abc", "slides": ""})
        self.assertEqual(cfg.video.slide_duration, Config().video.slide_duration)
        self.assertEqual(cfg.script.max_slides, Config().script.max_slides)


@unittest.skipUnless(FLASK_AVAILABLE, "Flask n'est pas installé")
class TestUploads(unittest.TestCase):
    def test_extension_refusee(self):
        class FakeStorage:
            filename = "virus.exe"

            def save(self, _target):
                raise AssertionError("ne doit jamais être enregistré")

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                save_uploads([FakeStorage()], Path(tmp))

    def test_liste_vide_refusee(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                save_uploads([], Path(tmp))


@unittest.skipUnless(FLASK_AVAILABLE, "Flask n'est pas installé")
class TestJobStore(unittest.TestCase):
    def test_creation_et_recuperation(self):
        store = JobStore()
        job = store.create("build")
        self.assertIs(store.get(job.id), job)
        self.assertIsNone(store.get("inconnu"))

    def test_identifiant_impose(self):
        store = JobStore()
        job = store.create("publish", job_id="abc-pub")
        self.assertEqual(job.id, "abc-pub")
        self.assertEqual(store.get("abc-pub").kind, "publish")


if __name__ == "__main__":
    unittest.main()
