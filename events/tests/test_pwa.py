"""Chronos installable sur un téléphone (PWA) : le manifeste, ses icônes, les
balises du <head>, les zones sûres. Pas de service worker, volontairement
(docs/superpowers/specs/2026-12-16-pwa-design.md)."""

import json
import re
import struct

from django.conf import settings
from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse

from admin_2fa.testing import force_admin_login
from config.pwa import COULEUR_THEME, ICONE_APPLE
from events.tests.factories import make_dossier, make_user


def taille_png(chemin_statique):
    """Largeur et hauteur lues dans l'en-tête IHDR du PNG (octets 16 à 23)."""
    fichier = finders.find(chemin_statique)
    if fichier is None:
        raise AssertionError(f"{chemin_statique} introuvable dans les statiques")
    with open(fichier, "rb") as f:
        tete = f.read(24)
    if tete[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError(f"{chemin_statique} n'est pas un PNG")
    return struct.unpack(">II", tete[16:24])


class ManifesteTests(TestCase):
    def manifeste(self):
        reponse = self.client.get("/manifest.webmanifest")
        self.assertEqual(reponse.status_code, 200)
        return reponse

    def test_adresse_stable_publique_et_type_mime(self):
        """Le navigateur le cherche sans cookie : public, à la racine, bon type."""
        self.assertEqual(reverse("manifeste"), "/manifest.webmanifest")
        reponse = self.manifeste()
        self.assertEqual(reponse["Content-Type"], "application/manifest+json; charset=utf-8")
        self.assertIn("max-age=3600", reponse["Cache-Control"])

    def test_une_app_autonome_nommee_chronos_a_la_racine(self):
        m = json.loads(self.manifeste().content)
        self.assertEqual(m["name"], "Chronos")
        self.assertEqual(m["short_name"], "Chronos")
        self.assertEqual(m["lang"], "fr")
        self.assertEqual(m["start_url"], "/")
        self.assertEqual(m["scope"], "/")
        self.assertEqual(m["display"], "standalone")
        self.assertRegex(m["background_color"], r"^#[0-9a-f]{6}$")
        # La barre d'état prend la couleur de la topbar (--chrome-bg), dans les deux thèmes.
        self.assertEqual(m["theme_color"], "#0f172a")

    def test_icones_existantes_a_leur_vraie_taille(self):
        icones = json.loads(self.manifeste().content)["icons"]
        prefixe = settings.STATIC_URL if settings.STATIC_URL.startswith("/") else "/" + settings.STATIC_URL
        for icone in icones:
            self.assertTrue(icone["src"].startswith(prefixe), icone["src"])
            chemin = icone["src"][len(prefixe):]
            self.assertEqual(icone["type"], "image/png")
            largeur, hauteur = taille_png(chemin)
            self.assertEqual(f"{largeur}x{hauteur}", icone["sizes"], chemin)
            # /static/ est gardé 7 jours en cache et les noms ne sont pas hachés :
            # changer une icône, c'est changer son nom.
            self.assertRegex(chemin, r"-v\d+\.png$")
        tailles = {(i["sizes"], i["purpose"]) for i in icones}
        self.assertIn(("192x192", "any"), tailles)
        self.assertIn(("512x512", "any"), tailles)
        self.assertIn(("512x512", "maskable"), tailles)

    def test_icone_apple_de_180(self):
        self.assertEqual(taille_png(ICONE_APPLE), (180, 180))
        self.assertRegex(ICONE_APPLE, r"-v\d+\.png$")

    def test_la_csp_couvre_le_manifeste(self):
        """Pas de `manifest-src` : c'est `default-src 'self'` qui l'autorise."""
        csp = self.client.get(reverse("account_login"))["Content-Security-Policy"]
        self.assertNotIn("manifest-src", csp)
        self.assertRegex(csp, r"(^|; )default-src 'self'(;|$)")

    def test_rien_ne_repond_en_ecriture(self):
        self.assertEqual(self.client.post("/manifest.webmanifest").status_code, 405)


class BalisesDuHeadTests(TestCase):
    def tete(self, url, connecte=None):
        if connecte:
            self.client.force_login(connecte)
        html = self.client.get(url).content.decode()
        return html[:html.index("</head>")]

    def verifier(self, tete):
        self.assertIn('<link rel="manifest" href="/manifest.webmanifest">', tete)
        apple = re.search(r'<link rel="apple-touch-icon" href="([^"]+)">', tete)
        self.assertIsNotNone(apple)
        self.assertTrue(apple.group(1).endswith(ICONE_APPLE))
        # Une seule couleur, sans `media` : la topbar est sombre dans les deux thèmes.
        self.assertEqual(re.findall(r'<meta name="theme-color"[^>]*>', tete),
                         [f'<meta name="theme-color" content="{COULEUR_THEME}">'])

    def test_page_de_connexion(self):
        tete = self.tete(reverse("account_login"))
        self.verifier(tete)
        self.assertIn('<meta name="mobile-web-app-capable" content="yes">', tete)
        self.assertIn('<meta name="apple-mobile-web-app-capable" content="yes">', tete)
        self.assertIn('<meta name="apple-mobile-web-app-title" content="Chronos">', tete)
        self.assertIn('<meta name="apple-mobile-web-app-status-bar-style" content="black">', tete)
        self.assertRegex(tete, r'<meta name="viewport" content="[^"]*viewport-fit=cover[^"]*">')

    def test_pages_du_compte(self):
        owner = make_user("owner")
        dossier = make_dossier(owner)
        self.verifier(self.tete(reverse("timeline", args=[dossier.pk]), connecte=owner))

    def test_admin(self):
        admin = make_user("chef", is_staff=True, is_superuser=True)
        force_admin_login(self.client, admin)
        reponse = self.client.get(reverse("admin:index"))
        self.assertEqual(reponse.status_code, 200)
        html = reponse.content.decode()
        self.verifier(html[:html.index("</head>")])
        self.assertIn("css/admin-mobile.css", html)

    def test_pas_de_service_worker(self):
        html = self.client.get(reverse("account_login")).content.decode()
        self.assertNotIn("serviceWorker", html)


class ZonesSuresTests(TestCase):
    def test_le_cadre_s_ecarte_de_l_encoche_et_de_la_barre_d_accueil(self):
        with open(finders.find("css/chronos.css"), encoding="utf-8") as f:
            css = f.read()
        for cote in ("top", "left", "right", "bottom"):
            self.assertIn(f"env(safe-area-inset-{cote})", css, cote)

    def test_cibles_tactiles_de_44_px(self):
        with open(finders.find("css/chronos.css"), encoding="utf-8") as f:
            css = f.read()
        self.assertIn("@media (pointer: coarse)", css)
        self.assertIn("min-height: 2.75rem", css)
