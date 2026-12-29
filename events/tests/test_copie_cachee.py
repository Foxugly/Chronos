"""Un courriel envoyé avec l'alias en copie cachée (Cci).

Aucun en-tête ne porte l'alias : le courriel n'est rattaché à un dossier que si
son auteur est une des « adresses d'envoi » du dossier, authentifiée (DMARC), et
s'il répond à un courriel déjà présent dans ce seul dossier.
"""

from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from events.courriels import analyser, expediteur_authentifie
from events.import_courriels import importer
from events.models import DossierAccess, Event, Journal
from events.tests.factories import grant, make_dossier, make_user
from events.tests.test_courriels import ALIAS, FausseBoite, MediaMixin, courriel

MOI = "jdupont@exemple.be"
DMARC_OK = ("mx.microsoft.com 1; spf=pass (sender IP is 192.0.2.1) smtp.mailfrom=exemple.be; "
            "dkim=pass header.d=exemple.be; dmarc=pass action=none header.from=exemple.be")
CITATION = (
    "Je conteste.\n\nJean\n\n________________________________\n"
    "De : ACME Bat <contact@acme-bat.example>\n"
    "Envoyé : lundi 28 septembre 2026 20:29\n"
    "À : Jean <jdupont@exemple.be>\n"
    "Objet : Mise en demeure\n\nNous vous mettons en demeure.\n"
)


def recu():
    """Le courriel auquel on répond, déjà au dossier."""
    return analyser(courriel(
        "Mise en demeure", "Nous vous mettons en demeure.", de="ACME Bat <contact@acme-bat.example>",
        a=MOI, recu="Mon, 28 Sep 2026 18:29:10 +0000", message_id="<med@acme-bat.example>").as_bytes())


def reponse(*, de="Jean <%s>" % MOI, texte=CITATION, authentification=DMARC_OK):
    m = courriel("RE: Mise en demeure", texte, de=de, a="contact@acme-bat.example",
                 recu="Tue, 29 Sep 2026 07:00:00 +0000", message_id="<reponse@exemple.be>")
    if authentification:
        m["Authentication-Results"] = authentification
    return m.as_bytes()


class CopieCacheeTests(MediaMixin, TestCase):
    def setUp(self):
        self.owner = make_user("owner")
        self.dossier = self.creer("Litige SDB", ALIAS)
        importer(self.dossier, recu())

    def creer(self, nom, alias):
        dossier = make_dossier(self.owner, name=nom)
        dossier.alias_courriel = alias
        dossier.adresses_envoi = MOI
        dossier.save()
        return dossier

    def relever(self, octets):
        boite, sortie = FausseBoite({"1": octets}), StringIO()
        with mock.patch("events.import_courriels.ClientGraph", return_value=boite):
            call_command("importer_courriels", stdout=sortie, stderr=StringIO())
        return boite, sortie.getvalue()

    def verifier_ignore(self, octets):
        avant = Event.objects.count()
        boite, sortie = self.relever(octets)
        self.assertEqual(boite.ranges, {})
        self.assertEqual(Event.objects.count(), avant)
        self.assertIn("1 sans alias", sortie)
        self.assertNotIn("Mise en demeure", sortie)

    def test_ma_reponse_en_copie_cachee_rejoint_le_dossier(self):
        boite, _ = self.relever(reponse())
        self.assertEqual(boite.ranges, {"1": "Litige SDB"})
        evenement = Event.objects.get(title__icontains="mise en demeure", reponse_a__isnull=False)
        self.assertEqual(evenement.dossier, self.dossier)
        self.assertEqual(evenement.reponse_a.expediteur.adresse, "contact@acme-bat.example")

    def test_une_adresse_non_declaree_est_ignoree(self):
        self.verifier_ignore(reponse(de="Intrus <intrus@exemple.be>"))

    def test_une_adresse_non_authentifiee_est_ignoree(self):
        self.verifier_ignore(reponse(authentification=None))
        self.verifier_ignore(reponse(authentification=DMARC_OK.replace("dmarc=pass", "dmarc=fail")))

    def test_un_courriel_qui_ne_repond_a_rien_est_ignore(self):
        self.verifier_ignore(reponse(texte="Un courriel sans rapport."))

    def test_un_courriel_present_dans_deux_dossiers_est_ignore(self):
        importer(self.creer("Autre litige", "autre@exemple.be"), recu())
        self.verifier_ignore(reponse())

    def test_un_dossier_qui_n_importe_plus_est_ignore(self):
        self.dossier.alias_courriel = None
        self.dossier.save()
        self.verifier_ignore(reponse())


class ExpediteurAuthentifieTests(TestCase):
    def test_l_adresse_quand_dmarc_reussit(self):
        self.assertEqual(expediteur_authentifie(reponse()), MOI)

    def test_un_dmarc_ecrit_dans_l_adresse_d_enveloppe_ne_compte_pas(self):
        faux = "mx.microsoft.com 1; spf=pass smtp.mailfrom=dmarc=pass@mal.example; dmarc=fail header.from=exemple.be"
        self.assertEqual(expediteur_authentifie(reponse(authentification=faux)), "")

    def test_deux_auteurs_ne_prouvent_rien(self):
        self.assertEqual(expediteur_authentifie(reponse(de="%s, intrus@exemple.be" % MOI)), "")


@override_settings(COURRIEL_BOITE="import@exemple.be")
class AdressesEnvoiTests(TestCase):
    def setUp(self):
        self.owner, self.writer = make_user("owner"), make_user("writer")
        self.dossier = make_dossier(self.owner)
        self.dossier.alias_courriel = ALIAS
        self.dossier.save()
        grant(self.dossier, self.writer, DossierAccess.Role.WRITE)
        self.url = reverse("dossier_adresses_envoi", args=[self.dossier.pk])

    def envoyer(self, texte):
        reponse = self.client.post(self.url, {"adresses_envoi": texte}, follow=True)
        self.dossier.refresh_from_db()
        return reponse

    def test_le_proprietaire_enregistre_ses_adresses(self):
        self.client.force_login(self.owner)
        page = self.envoyer(" JDupont@exemple.be, jean@autre.be\njdupont@exemple.be ")
        self.assertEqual(self.dossier.adresses_envoi, "jdupont@exemple.be\njean@autre.be")
        self.assertContains(page, "jean@autre.be")
        entree = Journal.objects.get(action=Journal.Action.DOSSIER_MODIFIE)
        self.assertEqual(entree.details["changements"]["adresses_envoi"],
                         ["", "jdupont@exemple.be\njean@autre.be"])

    def test_les_adresses_invalides_sont_refusees(self):
        self.client.force_login(self.owner)
        for texte in ("pas une adresse", ALIAS, "import@exemple.be",
                      "\n".join("a%d@exemple.be" % i for i in range(11))):
            with self.subTest(texte=texte):
                self.envoyer(texte)
                self.assertEqual(self.dossier.adresses_envoi, "")
        self.assertFalse(Journal.objects.exists())

    def test_les_autres_recoivent_un_404(self):
        for qui in (self.writer, make_user("stranger")):
            self.client.force_login(qui)
            self.assertEqual(self.client.post(self.url, {"adresses_envoi": MOI}).status_code, 404)
        self.dossier.refresh_from_db()
        self.assertEqual(self.dossier.adresses_envoi, "")
