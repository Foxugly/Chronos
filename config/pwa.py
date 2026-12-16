"""Le manifeste web : Chronos s'installe sur un téléphone comme une app (PWA).

Servi par une vue à une adresse stable, `/manifest.webmanifest`, plutôt que
depuis `static/` :

- **le type MIME** : `application/manifest+json` est posé ici, quel que soit le
  poste (le `mimetypes` de Windows ne connaît pas `.webmanifest`, et le
  `mime.types` de nginx ne le connaît que selon sa version) ;
- **pas de cache de 7 jours** : `/static/` part avec `expires 7d` chez nginx ;
  un manifeste modifié serait ignoré une semaine. Ici, une heure ;
- **les icônes par `static()`** : leur adresse suit `STATIC_URL`.

Public (`login_not_required`) : le navigateur va le chercher sans cookie de
session, y compris sur la page de connexion. Il ne contient rien du dossier.

**Pas de service worker**, volontairement : Chrome et Safari installent sans,
on n'a pas de page périmée en cache, et la CSP ne change pas (`default-src
'self'` couvre `manifest-src`). Voir docs/superpowers/specs/2026-12-16-pwa-design.md.
"""

import json

from django.contrib.auth.decorators import login_not_required
from django.http import HttpResponse
from django.templatetags.static import static
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe

# La couleur de la barre d'état : celle de la topbar (`--chrome-bg`), sombre
# dans les deux thèmes. Reprise telle quelle dans la balise `theme-color`.
COULEUR_THEME = "#0f172a"
# Le fond de l'écran de lancement : celui des pages (`--surface-2`, thème clair).
COULEUR_FOND = "#f8fafc"

# Noms versionnés : nginx garde `/static/` 7 jours en cache et le pipeline ne
# hache pas les noms. Changer une icône = nouveau nom (`-v2.png`).
ICONES = [
    ("img/pwa/chronos-192-v1.png", "192x192", "any"),
    ("img/pwa/chronos-512-v1.png", "512x512", "any"),
    ("img/pwa/chronos-maskable-512-v1.png", "512x512", "maskable"),
]
ICONE_APPLE = "img/pwa/chronos-180-v1.png"


def contenu_du_manifeste():
    return {
        "name": "Chronos",
        "short_name": "Chronos",
        "description": "La chronologie d'un dossier, pièces à l'appui.",
        "lang": "fr",
        "dir": "ltr",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": COULEUR_FOND,
        "theme_color": COULEUR_THEME,
        "icons": [
            {"src": static(chemin), "sizes": taille, "type": "image/png", "purpose": usage}
            for chemin, taille, usage in ICONES
        ],
    }


@login_not_required
@require_safe
@cache_control(public=True, max_age=3600)
def manifeste(request):
    return HttpResponse(
        json.dumps(contenu_du_manifeste(), ensure_ascii=False, indent=2),
        content_type="application/manifest+json; charset=utf-8",
    )
