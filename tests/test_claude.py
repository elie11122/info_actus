"""Tests du chemin Claude avec un client factice (aucun appel réseau)."""

import json
import types
import unittest

from reelgen import script as script_mod
from reelgen.script import (
    ScriptGenerationError,
    _call_with_create,
    build_script,
    normalize_script,
)
from reelgen.script import Slide

PAYLOAD = {
    "slides": [
        {"title": "Centre-ville piétonnisé dès septembre", "subtitle": "14 rues concernées"},
        {"title": "600 places créées en périphérie", "subtitle": ""},
        {"title": "Les commerçants réclament un test", "subtitle": "Six mois avant décision"},
    ],
    "caption": "Le centre historique passe aux piétons. Qu'en pensez-vous ?",
    "hashtags": ["#Piétonnisation", "urbanisme", "#actu"],
}


class FakeResponse:
    def __init__(self, payload=None, stop_reason="end_turn", category=None):
        self.stop_reason = stop_reason
        self.stop_details = (
            types.SimpleNamespace(category=category, explanation="") if category else None
        )
        text = json.dumps(payload, ensure_ascii=False) if payload is not None else "{}"
        self.content = [types.SimpleNamespace(type="text", text=text)]


class FakeClient:
    def __init__(self, response):
        self.captured = {}
        self.messages = types.SimpleNamespace(create=self._create)
        self._response = response

    def _create(self, **kwargs):
        self.captured = kwargs
        return self._response


class TestAppelCreate(unittest.TestCase):
    def test_json_schema_injecte_et_effort_conserve(self):
        client = FakeClient(FakeResponse(PAYLOAD))
        payload = _call_with_create(
            client,
            {
                "model": "claude-opus-5",
                "max_tokens": 8000,
                "output_config": {"effort": "medium"},
                "messages": [],
            },
        )
        self.assertEqual(payload["caption"], PAYLOAD["caption"])
        cfg = client.captured["output_config"]
        self.assertEqual(cfg["effort"], "medium")
        self.assertEqual(cfg["format"]["type"], "json_schema")

    def test_refus_leve_une_erreur_explicite(self):
        client = FakeClient(FakeResponse(stop_reason="refusal", category="cyber"))
        with self.assertRaises(ScriptGenerationError) as ctx:
            _call_with_create(client, {"model": "m", "max_tokens": 10, "messages": []})
        self.assertIn("cyber", str(ctx.exception))

    def test_json_invalide_leve(self):
        response = FakeResponse()
        response.content = [types.SimpleNamespace(type="text", text="pas du json")]
        with self.assertRaises(ScriptGenerationError):
            _call_with_create(FakeClient(response), {"model": "m", "max_tokens": 10, "messages": []})


class TestNormalisation(unittest.TestCase):
    def test_titre_sans_point_final_et_hashtags_nettoyes(self):
        result = normalize_script(
            [Slide("Une décision actée.", "Détail."), Slide("Deuxième point.")],
            "Légende",
            PAYLOAD["hashtags"],
            max_slides=6,
            hashtag_count=5,
            slide_duration=3.0,
            source="claude",
        )
        self.assertEqual(result.slides[0].title, "Une décision actée")
        self.assertEqual(result.hashtags, ["#pietonnisation", "#urbanisme", "#actu"])
        self.assertEqual(result.slides[0].duration, 3.0)

    def test_aucune_slide_exploitable(self):
        with self.assertRaises(ScriptGenerationError):
            normalize_script(
                [Slide("   ")], "", [], max_slides=3, hashtag_count=3,
                slide_duration=3.0, source="claude",
            )


class TestBascule(unittest.TestCase):
    def test_echec_claude_bascule_sur_heuristique(self):
        messages = []
        original = script_mod.generate_script
        script_mod.generate_script = lambda *a, **k: (_ for _ in ()).throw(
            ScriptGenerationError("panne simulée")
        )
        try:
            result = build_script(
                "Une phrase. Une deuxième phrase. Une troisième phrase.",
                api_key="sk-test",
                on_fallback=messages.append,
                max_slides=3,
            )
        finally:
            script_mod.generate_script = original

        self.assertEqual(result.source, "heuristic")
        self.assertEqual(messages, ["panne simulée"])

    def test_no_llm_ne_tente_rien(self):
        messages = []
        result = build_script(
            "Une phrase. Une deuxième phrase.",
            api_key="sk-test",
            use_llm=False,
            on_fallback=messages.append,
        )
        self.assertEqual(result.source, "heuristic")
        self.assertEqual(messages, [])


if __name__ == "__main__":
    unittest.main()
