"""Durcissement systemd de chronos-gunicorn (OPERATIONS.md §3.22), vérifié sur le fichier.

Une unité ne s'éprouve qu'en production : ce garde-fou empêche le bloc de disparaître
lors d'une modification ultérieure.
"""

from pathlib import Path

from django.test import SimpleTestCase

UNITE = Path(__file__).resolve().parents[2] / "deploy" / "chronos-gunicorn.service"
DIRECTIVES = (
    "NoNewPrivileges=yes",
    "PrivateTmp=yes",
    "ProtectSystem=full",
    "ProtectKernelTunables=yes",
    "ProtectControlGroups=yes",
    "RestrictSUIDSGID=yes",
)


class UtilisateurDedieTests(SimpleTestCase):
    """Backlog #19 : Chronos ne partage plus l'utilisateur `django` des autres sites."""

    def test_plus_rien_sous_django(self):
        racine = UNITE.parents[1]
        fichiers = [*(racine / "deploy").rglob("*"), racine / ".github/workflows/deploy.yml"]
        for fichier in (f for f in fichiers if f.is_file()):
            texte = fichier.read_text(encoding="utf-8")
            for reste in ("/var/www/django_websites", "sudo -u django", "User=django", "django:www-data"):
                with self.subTest(fichier=fichier.name, reste=reste):
                    self.assertNotIn(reste, texte)

    def test_les_secrets_ne_passent_pas_en_argument(self):
        texte = (UNITE.parent / "fetch-env-from-ssm.sh").read_text(encoding="utf-8")
        self.assertIn("json.load(sys.stdin)", texte)
        self.assertNotIn('"$PFX_FILE" "$OUT"', texte)


class DurcissementGunicornTests(SimpleTestCase):
    def setUp(self):
        self.lignes = UNITE.read_text(encoding="utf-8").splitlines()

    def test_le_bloc_de_durcissement_est_present(self):
        for directive in DIRECTIVES:
            self.assertIn(directive, self.lignes)

    def test_jamais_protectsystem_strict(self):
        """strict rendrait les pièces (/srv/chronos) en lecture seule."""
        self.assertNotIn("ProtectSystem=strict", self.lignes)

    def test_aucune_commande_n_appelle_sudo(self):
        """NoNewPrivileges=yes rend sudo inopérant dans l'unité."""
        for ligne in self.lignes:
            if ligne.startswith("Exec"):
                self.assertNotIn("sudo", ligne)

    def test_socket_de_controle_coupe(self):
        """gunicorn >= 25.1 ouvre $HOME/.gunicorn/gunicorn.ctl, partagé par tous les sites de django."""
        exec_start = [ligne for ligne in self.lignes if ligne.startswith("ExecStart=")]
        self.assertEqual(len(exec_start), 1)
        self.assertIn("--no-control-socket", exec_start[0])
