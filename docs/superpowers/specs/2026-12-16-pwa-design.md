# Chronos installable sur téléphone (PWA) — design court

**Intention.** Ouvrir Chronos depuis l'écran d'accueil du téléphone, comme une app, sans
rien installer d'autre. Même modèle que Fleet (Fleet_frontend#72), adapté à un site Django
rendu côté serveur.

**Ce qui est fait.**
- **Manifeste** à `/manifest.webmanifest`, servi par une petite vue (`config/pwa.py`), pas
  depuis `static/` : le type `application/manifest+json` est posé par Django quel que soit le
  `mime.types` de nginx ou le `mimetypes` de Windows ; `/static/` part avec `expires 7d`
  chez nginx, la vue avec `max-age=3600` ; les icônes passent par `static()`. Public
  (`login_not_required`) : le navigateur le cherche sans cookie. Aucune donnée du dossier.
  Nom « Chronos », `lang` fr, `start_url` et `scope` `/`, `display: standalone`, fond
  `#f8fafc` (`--surface-2`), `theme_color` `#0f172a` (`--chrome-bg`, la topbar).
- **Icônes** `static/img/pwa/chronos-{192,512,maskable-512,180}-v1.png` : le logo (horloge)
  sur le dégradé sombre de la topbar ; la maskable garde le logo dans la zone sûre de 80 %.
  Noms versionnés : `/static/` est en cache 7 jours et le pipeline ne hache pas les noms.
- **`<head>` de `base.html`** : `link rel="manifest"`, `theme-color` (une seule couleur, la
  topbar est sombre dans les deux thèmes), `apple-touch-icon`, `apple-mobile-web-app-*`
  (barre d'état `black`), `mobile-web-app-capable`, `viewport-fit=cover`. L'admin reçoit le
  manifeste, la couleur et l'icône par `templates/admin/base_site.html`.
- **Zones sûres** : topbar, contenu et footer s'écartent de l'encoche et de la barre
  d'accueil (`env(safe-area-inset-*)`, `chronos.css`).
- **Pas de service worker** : Chrome et Safari installent sans ; pas de page périmée en
  cache ; CSP inchangée (`default-src 'self'` couvre `manifest-src`). Hors ligne = la page
  d'erreur du navigateur.
- **Mobile 360–430 px** : aucune page ne défile de côté. Seule la vue *Liste* cassait (les
  trois boutons, posés par-dessus la ligne, recouvraient la source et cachaient le titre) :
  sous 640 px le résumé passe sur deux lignes et les boutons ont leur propre rangée. Au
  doigt (`pointer: coarse`), boutons, champs, onglets, menus et barre Quill font 44 px ;
  l'admin aussi (`static/css/admin-mobile.css`). La souris garde les gabarits denses.

**Vérifié par.** `events/tests/test_pwa.py` (manifeste joignable, type, champs ; icônes
présentes à leur vraie taille PNG ; balises du `<head>` sur la connexion, un dossier et
l'admin ; CSP). Contrôle local à 360, 390 et 430 px (clair et sombre) de chaque page —
connexion, inscription, 2FA admin, dossiers, quatre onglets, mois, semaine, détail,
formulaire, suppression, journal, paramètres, partage, liens, pages admin — avec Playwright
contre `runserver` sur une base jetable remplie de données fictives :
`scrollWidth <= innerWidth` partout, plus captures. Pas de contrôle navigateur en CI.

**Non-objectifs.** Hors-ligne, notifications, partage vers l'app, store.
