"""
Cartes retrouvées - UIDT (Université Iba Der Thiam de Thiès)
Site Flask : déclarer une carte d'étudiant trouvée, chercher la sienne, la récupérer.

Lancer en local :  python app.py   puis ouvrir http://127.0.0.1:5000
En ligne        :  gunicorn app:app

Un seul fichier, rien d'autre à créer. Installation :  pip install flask gunicorn
"""
import json
import os
import re
import secrets
import sqlite3
import time
import unicodedata
import zlib
from datetime import date, datetime, timedelta
from urllib.parse import quote

from jinja2 import DictLoader
from flask import (Flask, Response, abort, flash, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.middleware.proxy_fix import ProxyFix

BASE = os.path.dirname(os.path.abspath(__file__))
# Dossier où la base est gardée. Sur un hébergeur qui efface le disque à chaque
# redémarrage, pointe DATA_DIR vers un dossier persistant (disque/volume).
DATA_DIR = os.environ.get("DATA_DIR", BASE)
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "cartes.db")
PAR_PAGE = 20
CHAMPS_SAUVEGARDE = ("nom", "numero", "ufr", "lieu", "date_trouvee", "finder_nom",
                     "finder_tel", "remarque", "statut", "cree_le")


# ---------- Secrets : jamais écrits dans le code ----------
def secret_persistant(nom_fichier, generateur):
    """Lit un secret dans DATA_DIR, ou le crée au premier lancement.
    Renvoie (valeur, vient_d_etre_cree)."""
    chemin = os.path.join(DATA_DIR, nom_fichier)
    try:
        with open(chemin, encoding="utf-8") as f:
            valeur = f.read().strip()
        if valeur:
            return valeur, False
    except FileNotFoundError:
        pass
    valeur = generateur()
    with open(chemin, "w", encoding="utf-8") as f:
        f.write(valeur)
    try:
        os.chmod(chemin, 0o600)
    except OSError:
        pass
    return valeur, True


SECRET_KEY = os.environ.get("SECRET_KEY") or secret_persistant(
    ".secret_key", lambda: secrets.token_hex(32))[0]

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")
if not ADMIN_PASSWORD:
    ADMIN_PASSWORD, cree = secret_persistant(
        ".admin_password", lambda: secrets.token_urlsafe(12))
    if cree:
        print(f"\n>>> Mot de passe admin généré : {ADMIN_PASSWORD}"
              f"\n>>> (gardé dans {os.path.join(DATA_DIR, '.admin_password')}; "
              "en ligne, définis plutôt ADMIN_PASSWORD)\n")

# ======================================================================
# PAGES (templates) ET STYLE, tout est dans ce fichier
# ======================================================================
TEMPLATES = {
    "base.html": r'''<!doctype html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex, nofollow">
  <meta name="color-scheme" content="light dark">
  <title>{% block titre %}Cartes retrouvées{% endblock %} - UIDT</title>
  <link rel="stylesheet" href="{{ url_for('style_css', v=css_v) }}">
</head>
<body>
  <header class="entete">
    <a class="marque" href="{{ url_for('accueil') }}">Cartes retrouvées</a>
    <nav>
      <a href="{{ url_for('accueil') }}">Chercher</a>
      <a href="{{ url_for('declarer') }}">J'ai trouvé une carte</a>
    </nav>
  </header>
  <main>
    {% with messages = get_flashed_messages(with_categories=true) %}
      {% for categorie, message in messages %}
        <p class="message {{ categorie }}" role="status">{{ message }}</p>
      {% endfor %}
    {% endwith %}
    {% block contenu %}{% endblock %}
  </main>
  <footer class="pied">
    <span>Université Iba Der Thiam de Thiès</span>
    <a href="{{ url_for('admin') }}">Administration</a>
  </footer>
</body>
</html>
''',
    "accueil.html": r'''{% extends "base.html" %}
{% block contenu %}
<h1>Retrouve ta carte d'étudiant</h1>
<p class="intro">Cherche ton nom ou ton numéro de carte. Si quelqu'un l'a trouvée, contacte-le sur WhatsApp.</p>

<form class="recherche" method="get" action="{{ url_for('accueil') }}" role="search">
  <label class="invisible" for="q">Ton nom ou ton numéro de carte</label>
  <input id="q" type="search" name="q" value="{{ q }}" maxlength="80"
         placeholder="Ton nom ou ton numéro de carte" autocomplete="off">
  <button type="submit">Chercher</button>
</form>

{% if cartes %}
  <p class="compte">
    {% if q %}{{ total }} résultat{{ 's' if total > 1 }} pour « {{ q }} »
    {% else %}{{ total }} carte{{ 's' if total > 1 }} en attente de son propriétaire{% endif %}
  </p>
  <ul class="liste">
    {% for c in cartes %}
    <li>
      <a class="carte-id" href="{{ url_for('carte', carte_id=c.id) }}">
        <strong class="nom">{{ c.nom }}</strong>
        {% if c.ufr %}<span class="ufr">{{ c.ufr }}</span>{% endif %}
        <span class="numero">N° {{ c.numero | masque }}</span>
        <span class="trouve">Trouvée à {{ c.lieu }} le {{ c.date_trouvee | jour }}</span>
      </a>
    </li>
    {% endfor %}
  </ul>
  {% if pages > 1 %}
  <nav class="pages" aria-label="Pages de résultats">
    {% if page > 1 %}<a href="{{ url_for('accueil', q=q or None, page=page - 1) }}">Page précédente</a>{% endif %}
    <span>Page {{ page }} sur {{ pages }}</span>
    {% if page < pages %}<a href="{{ url_for('accueil', q=q or None, page=page + 1) }}">Page suivante</a>{% endif %}
  </nav>
  {% endif %}
{% else %}
  <div class="vide">
    {% if q %}
      <p>Aucune carte ne correspond à « {{ q }} ».</p>
      <p>Vérifie l'orthographe, ou cherche avec ton seul nom de famille. De nouvelles cartes sont publiées régulièrement.</p>
    {% else %}
      <p>Aucune carte n'est publiée pour l'instant.</p>
      <p>Si tu en as trouvé une, déclare-la pour que son propriétaire puisse te contacter.</p>
    {% endif %}
    <a class="bouton" href="{{ url_for('declarer') }}">Déclarer une carte trouvée</a>
  </div>
{% endif %}
{% endblock %}
''',
    "declarer.html": r'''{% extends "base.html" %}
{% block titre %}Déclarer une carte{% endblock %}
{% block contenu %}
<h1>Déclarer une carte trouvée</h1>
<p class="intro">Ton numéro de téléphone n'est jamais affiché sur le site : il sert uniquement au bouton WhatsApp du propriétaire.</p>

{% if erreurs %}
<div class="message erreur" role="alert">
  <ul>{% for e in erreurs %}<li>{{ e }}</li>{% endfor %}</ul>
</div>
{% endif %}

<form class="formulaire" method="post" action="{{ url_for('declarer') }}">
  <input type="hidden" name="csrf" value="{{ csrf_token() }}">
  <div class="piege" aria-hidden="true">
    <label>Ne remplis pas ce champ <input type="text" name="site_web" tabindex="-1" autocomplete="off"></label>
  </div>

  <label for="nom">Nom complet sur la carte</label>
  <input id="nom" name="nom" value="{{ c.nom }}" required minlength="3" maxlength="120" autocomplete="off">

  <label for="numero">Numéro de la carte <small>(facultatif)</small></label>
  <input id="numero" name="numero" value="{{ c.numero }}" maxlength="120" autocomplete="off">
  <small class="aide">Seuls les 3 derniers caractères seront affichés.</small>

  <label for="ufr">UFR ou filière <small>(facultatif)</small></label>
  <input id="ufr" name="ufr" value="{{ c.ufr }}" maxlength="120">

  <label for="lieu">Où l'as-tu trouvée ?</label>
  <input id="lieu" name="lieu" value="{{ c.lieu }}" required maxlength="120" placeholder="Ex. devant l'amphi, restaurant universitaire">

  <label for="date_trouvee">Date</label>
  <input id="date_trouvee" type="date" name="date_trouvee" value="{{ c.date_trouvee }}" max="{{ aujourdhui }}" required>

  <label for="finder_nom">Ton prénom <small>(facultatif)</small></label>
  <input id="finder_nom" name="finder_nom" value="{{ c.finder_nom }}" maxlength="120">

  <label for="finder_tel">Ton numéro WhatsApp</label>
  <input id="finder_tel" type="tel" inputmode="tel" name="finder_tel" value="{{ c.finder_tel }}" required maxlength="120" placeholder="77 123 45 67">

  <label for="remarque">Remarque <small>(facultatif)</small></label>
  <textarea id="remarque" name="remarque" rows="3" maxlength="300">{{ c.remarque }}</textarea>

  <button type="submit">Publier la carte</button>
</form>
{% endblock %}
''',
    "carte.html": r'''{% extends "base.html" %}
{% block titre %}Carte de {{ c.nom }}{% endblock %}
{% block contenu %}
<a class="retour" href="{{ url_for('accueil') }}">Retour à la recherche</a>

<article class="carte-id grande">
  <h1 class="nom">{{ c.nom }}</h1>
  {% if c.ufr %}<span class="ufr">{{ c.ufr }}</span>{% endif %}
  <span class="numero">N° {{ c.numero | masque }}</span>
  <dl>
    <dt>Trouvée à</dt><dd>{{ c.lieu }}</dd>
    <dt>Le</dt><dd>{{ c.date_trouvee | jour }}</dd>
    {% if c.finder_nom %}<dt>Trouvée par</dt><dd>{{ c.finder_nom }}</dd>{% endif %}
    {% if c.remarque %}<dt>Remarque</dt><dd>{{ c.remarque }}</dd>{% endif %}
  </dl>
</article>

{% if c.statut == 'rendue' %}
  <p class="badge-rendue">Cette carte a été rendue à son propriétaire.</p>
{% else %}
  <section class="recuperer">
    <h2>C'est ta carte ?</h2>
    <p>Écris à la personne qui l'a trouvée. Rencontrez-vous dans un lieu fréquenté du campus et présente une pièce d'identité.</p>
    <form method="post" action="{{ url_for('contacter', carte_id=c.id) }}">
      <input type="hidden" name="csrf" value="{{ csrf_token() }}">
      <button type="submit">Contacter sur WhatsApp</button>
    </form>
  </section>
{% endif %}

{% if est_admin %}
  <section class="recuperer">
    <h2>Administration</h2>
    <p>Numéro du finder : {{ c.finder_tel }}</p>
  </section>
{% endif %}
{% endblock %}
''',
    "admin_connexion.html": r'''{% extends "base.html" %}
{% block titre %}Administration{% endblock %}
{% block contenu %}
<h1>Administration</h1>
<form class="formulaire" method="post" action="{{ url_for('admin') }}">
  <input type="hidden" name="csrf" value="{{ csrf_token() }}">
  <label for="mot_de_passe">Mot de passe</label>
  <input id="mot_de_passe" type="password" name="mot_de_passe" required autofocus autocomplete="current-password">
  <button type="submit">Se connecter</button>
</form>
{% endblock %}
''',
    "admin.html": r'''{% extends "base.html" %}
{% block titre %}Administration{% endblock %}
{% block contenu %}
<h1>Administration</h1>
<p class="intro">{{ nb_trouvees }} carte{{ 's' if nb_trouvees > 1 }} en attente de son propriétaire.</p>

<div class="outils">
  <a class="bouton secondaire" href="{{ url_for('exporter') }}">Télécharger la sauvegarde</a>
  <form method="post" action="{{ url_for('importer') }}" enctype="multipart/form-data">
    <input type="hidden" name="csrf" value="{{ csrf_token() }}">
    <label class="invisible" for="sauvegarde">Fichier de sauvegarde</label>
    <input id="sauvegarde" type="file" name="sauvegarde" accept=".json,application/json" required>
    <button type="submit" class="secondaire">Restaurer une sauvegarde</button>
  </form>
  <form method="post" action="{{ url_for('deconnexion') }}">
    <input type="hidden" name="csrf" value="{{ csrf_token() }}">
    <button type="submit" class="secondaire">Se déconnecter</button>
  </form>
</div>

<div class="tableau">
<table>
  <thead>
    <tr><th>Carte</th><th>Trouvée</th><th>Contact</th><th>Statut</th><th>Actions</th></tr>
  </thead>
  <tbody>
  {% for c in cartes %}
    <tr>
      <td><a href="{{ url_for('carte', carte_id=c.id) }}">{{ c.nom }}</a><br><small>{{ c.numero or 'sans numéro' }}{% if c.ufr %}, {{ c.ufr }}{% endif %}</small></td>
      <td>{{ c.lieu }}<br><small>{{ c.date_trouvee | jour }}</small></td>
      <td>{{ c.finder_nom or '' }}<br><a href="{{ lien_whatsapp(c.finder_tel) }}">{{ c.finder_tel }}</a></td>
      <td>{{ 'Rendue' if c.statut == 'rendue' else 'En attente' }}</td>
      <td class="actions">
        {% if c.statut != 'rendue' %}
        <form method="post" action="{{ url_for('marquer_rendue', carte_id=c.id) }}">
          <input type="hidden" name="csrf" value="{{ csrf_token() }}">
          <button type="submit" class="secondaire">Marquer rendue</button>
        </form>
        {% endif %}
        <details>
          <summary>Supprimer</summary>
          <form method="post" action="{{ url_for('supprimer', carte_id=c.id) }}">
            <input type="hidden" name="csrf" value="{{ csrf_token() }}">
            <button type="submit" class="danger">Confirmer la suppression</button>
          </form>
        </details>
      </td>
    </tr>
  {% else %}
    <tr><td colspan="5">Aucune carte pour l'instant.</td></tr>
  {% endfor %}
  </tbody>
</table>
</div>
{% endblock %}
''',
    "erreur.html": r'''{% extends "base.html" %}
{% block titre %}{{ titre }}{% endblock %}
{% block contenu %}
<div class="vide">
  <h1>{{ titre }}</h1>
  <p>{{ texte }}</p>
  <a class="bouton" href="{{ url_for('accueil') }}">Retour à l'accueil</a>
</div>
{% endblock %}
''',
}

CSS = r''':root {
  --fond: #f2f5f3;
  --surface: #ffffff;
  --encre: #15211b;
  --discret: #56645c;
  --trait: #d5ddd8;
  --vert: #0e6b4d;
  --vert-fonce: #0a5039;
  --jaune: #f2b705;
  --rouge: #b3261e;
  --sur-vert: #ffffff;
  color-scheme: light dark;
}
@media (prefers-color-scheme: dark) {
  :root {
    --fond: #0d1411;
    --surface: #16201b;
    --encre: #e8efeb;
    --discret: #9aa9a1;
    --trait: #2a3831;
    --vert: #3fbf92;
    --vert-fonce: #5fd3a8;
    --rouge: #ff8a80;
    --sur-vert: #08130e;
  }
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  background: var(--fond);
  color: var(--encre);
  font: 16px/1.55 "Segoe UI", system-ui, -apple-system, Roboto, sans-serif;
}
a { color: var(--vert); }
h1 { font-size: 1.7rem; line-height: 1.2; margin: 0 0 .5rem; }
h2 { font-size: 1.15rem; margin: 0 0 .5rem; }
small { color: var(--discret); }
:focus-visible { outline: 3px solid var(--jaune); outline-offset: 2px; }

.entete, .pied, main { max-width: 760px; margin: 0 auto; padding-left: 1rem; padding-right: 1rem; }
.entete { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .5rem 1.5rem; padding-top: 1rem; padding-bottom: 1rem; border-bottom: 1px solid var(--trait); }
.marque { font-weight: 700; font-size: 1.1rem; color: var(--encre); text-decoration: none; }
.entete nav { display: flex; gap: 1.25rem; }
.entete nav a { color: var(--encre); }
main { padding-top: 1.75rem; padding-bottom: 2rem; min-height: 70vh; }
.pied { display: flex; justify-content: space-between; gap: 1rem; padding-top: 1rem; padding-bottom: 2rem; color: var(--discret); font-size: .9rem; border-top: 1px solid var(--trait); }
.pied a { color: var(--discret); }
.intro { color: var(--discret); margin: 0 0 1.25rem; max-width: 60ch; }
.invisible { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }

/* Boutons et champs */
button, .bouton {
  display: inline-block; cursor: pointer; border: 0; border-radius: 8px;
  background: var(--vert); color: var(--sur-vert);
  font: inherit; font-weight: 600; padding: .65rem 1.1rem; text-decoration: none;
}
button:hover, .bouton:hover { background: var(--vert-fonce); }
button.secondaire, .bouton.secondaire { background: transparent; color: var(--vert); border: 1.5px solid var(--vert); }
button.danger { background: var(--rouge); color: #fff; }
input, textarea {
  width: 100%; font: inherit; color: var(--encre); background: var(--surface);
  border: 1.5px solid var(--trait); border-radius: 8px; padding: .6rem .75rem;
}
input:focus, textarea:focus { border-color: var(--vert); }
input[type=file] { padding: .4rem; }

.recherche { display: flex; gap: .5rem; margin-bottom: 1.5rem; }
.recherche button { flex: none; }
.formulaire { display: grid; gap: .35rem; max-width: 520px; }
.formulaire label { font-weight: 600; margin-top: .7rem; }
.formulaire button { margin-top: 1.2rem; justify-self: start; }
.aide { margin-top: -.1rem; }
.piege { position: absolute; left: -9999px; height: 0; overflow: hidden; }

/* Carte d'étudiant : le motif du site */
.liste { list-style: none; margin: 0; padding: 0; display: grid; gap: .85rem; }
.carte-id {
  position: relative; display: grid; gap: .15rem;
  background: var(--surface); color: var(--encre); text-decoration: none;
  border: 1px solid var(--trait); border-left: 8px solid var(--vert);
  border-radius: 12px; padding: 1rem 1rem 1rem 1.1rem;
}
.carte-id::after {  /* encoche du cordon */
  content: ""; position: absolute; top: .55rem; right: 1rem;
  width: 34px; height: 8px; border-radius: 4px; background: var(--fond);
  box-shadow: inset 0 0 0 1px var(--trait);
}
a.carte-id:hover { border-color: var(--vert); }
.carte-id .nom { font-size: 1.1rem; padding-right: 3rem; }
.carte-id .ufr { color: var(--discret); }
.carte-id .numero { font-family: ui-monospace, Consolas, monospace; letter-spacing: .06em; margin-top: .35rem; }
.carte-id .trouve { color: var(--discret); font-size: .92rem; }
.carte-id.grande { padding: 1.4rem 1.4rem 1.4rem 1.5rem; border-left-color: var(--jaune); margin-bottom: 1.5rem; }
.carte-id.grande .nom { font-size: 1.5rem; margin: 0; }
.carte-id dl { display: grid; grid-template-columns: max-content 1fr; gap: .25rem 1rem; margin: 1rem 0 0; }
.carte-id dt { color: var(--discret); }
.carte-id dd { margin: 0; }

.compte { color: var(--discret); margin: 0 0 .85rem; }
.pages { display: flex; justify-content: space-between; align-items: center; gap: 1rem; margin-top: 1.5rem; color: var(--discret); }
.vide { padding: 1.5rem 0; max-width: 52ch; }
.vide .bouton { margin-top: .5rem; }
.retour { display: inline-block; margin-bottom: 1rem; }
.recuperer { border-top: 1px solid var(--trait); padding-top: 1.25rem; margin-top: 1.25rem; max-width: 56ch; }
.badge-rendue { display: inline-block; background: var(--jaune); color: #2b2100; font-weight: 600; padding: .5rem .9rem; border-radius: 8px; }

/* Messages */
.message { border-radius: 8px; padding: .7rem 1rem; margin: 0 0 1.25rem; background: var(--surface); border: 1px solid var(--trait); border-left: 6px solid var(--vert); }
.message.erreur { border-left-color: var(--rouge); }
.message ul { margin: 0; padding-left: 1.1rem; }

/* Administration */
.outils { display: flex; flex-wrap: wrap; gap: .75rem; align-items: center; margin-bottom: 1.25rem; }
.outils form { display: flex; gap: .5rem; align-items: center; }
.outils input[type=file] { width: auto; }
.tableau { overflow-x: auto; border: 1px solid var(--trait); border-radius: 12px; background: var(--surface); }
table { width: 100%; border-collapse: collapse; font-size: .92rem; }
th, td { text-align: left; vertical-align: top; padding: .65rem .75rem; border-bottom: 1px solid var(--trait); }
th { color: var(--discret); font-weight: 600; white-space: nowrap; }
tr:last-child td { border-bottom: 0; }
.actions { display: grid; gap: .4rem; min-width: 11rem; }
.actions button { padding: .4rem .7rem; font-size: .88rem; }
details summary { cursor: pointer; color: var(--rouge); }
details form { margin-top: .4rem; }

@media (max-width: 520px) {
  .recherche { flex-direction: column; }
  .recherche button { width: 100%; }
  h1 { font-size: 1.45rem; }
}
@media (prefers-reduced-motion: no-preference) {
  .carte-id { transition: border-color .15s; }
}
'''


app = Flask(__name__, static_folder=None)
app.jinja_loader = DictLoader(TEMPLATES)
app.config.update(
    SECRET_KEY=SECRET_KEY,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    # Mets COOKIE_SECURE=1 une fois le site en HTTPS
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,          # 2 Mo max par envoi
)
# Derrière le proxy de l'hébergeur, retrouve la vraie adresse IP du visiteur
if os.environ.get("TRUST_PROXY", "1") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

CSS_VERSION = zlib.crc32(CSS.encode())


# ---------- Outils ----------
def normaliser(texte):
    texte = unicodedata.normalize("NFD", texte or "")
    texte = "".join(c for c in texte if unicodedata.category(c) != "Mn")
    return texte.lower().strip()


def construire_recherche(nom, numero, ufr):
    """Texte sans accents ni majuscules, enregistré pour une recherche rapide."""
    return normaliser(f"{nom or ''} {numero or ''} {ufr or ''}")


def chiffres(tel):
    return re.sub(r"\D", "", tel or "")


def lien_whatsapp(tel):
    d = chiffres(tel)
    if d.startswith("00"):
        d = d[2:]
    if len(d) == 9:
        d = "221" + d
    return f"https://wa.me/{d}"


# ---------- Limitation des abus (en mémoire) ----------
_essais = {}


def _recent(cle, fenetre):
    maintenant = time.time()
    liste = [t for t in _essais.get(cle, []) if maintenant - t < fenetre]
    _essais[cle] = liste
    if len(_essais) > 5000:  # nettoyage pour ne pas grossir sans fin
        for k in [k for k, v in _essais.items() if not v or maintenant - v[-1] > 3600]:
            _essais.pop(k, None)
    return liste


def trop_d_essais(action, maximum, fenetre):
    return len(_recent((action, request.remote_addr), fenetre)) >= maximum


def noter(action, fenetre=3600):
    _recent((action, request.remote_addr), fenetre).append(time.time())


def autorise(action, maximum, fenetre):
    """Vrai si l'action est permise, et la compte."""
    if trop_d_essais(action, maximum, fenetre):
        return False
    noter(action, fenetre)
    return True


# ---------- Base de données ----------
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=5)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA synchronous=NORMAL")
    return g.db


@app.teardown_appcontext
def fermer_db(_exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")  # lectures et écritures sans se bloquer
    conn.execute(
        """CREATE TABLE IF NOT EXISTS cartes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nom TEXT NOT NULL,
            numero TEXT,
            ufr TEXT,
            lieu TEXT NOT NULL,
            date_trouvee TEXT NOT NULL,
            finder_nom TEXT,
            finder_tel TEXT NOT NULL,
            remarque TEXT,
            statut TEXT NOT NULL DEFAULT 'trouvee',
            cree_le TEXT NOT NULL,
            recherche TEXT NOT NULL DEFAULT ''
        )"""
    )
    # Anciennes bases : ajoute la colonne de recherche et la remplit
    colonnes = {r[1] for r in conn.execute("PRAGMA table_info(cartes)")}
    if "recherche" not in colonnes:
        conn.execute("ALTER TABLE cartes ADD COLUMN recherche TEXT NOT NULL DEFAULT ''")
    for r in conn.execute("SELECT id, nom, numero, ufr FROM cartes WHERE recherche = ''").fetchall():
        conn.execute("UPDATE cartes SET recherche=? WHERE id=?",
                     (construire_recherche(r[1], r[2], r[3]), r[0]))
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cartes_liste "
                 "ON cartes(statut, date_trouvee DESC, id DESC)")
    conn.commit()
    conn.close()


# ---------- Sécurité : CSRF, en-têtes ----------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


@app.before_request
def verifier_csrf():
    if request.method == "POST":
        jeton = session.get("csrf", "")
        envoye = request.form.get("csrf", "")
        if not jeton or not secrets.compare_digest(jeton.encode(), envoye.encode()):
            abort(400)


@app.after_request
def en_tetes(rep):
    rep.headers["X-Content-Type-Options"] = "nosniff"
    rep.headers["X-Frame-Options"] = "DENY"
    rep.headers["Referrer-Policy"] = "same-origin"
    # Les noms d'étudiants ne doivent pas apparaître dans Google
    rep.headers["X-Robots-Tag"] = "noindex, nofollow"
    rep.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'self'")
    if request.path.startswith("/admin"):
        rep.headers["Cache-Control"] = "no-store"
    return rep


@app.context_processor
def contexte():
    return {"est_admin": bool(session.get("admin")), "css_v": CSS_VERSION}


app.jinja_env.globals["csrf_token"] = csrf_token
app.jinja_env.globals["lien_whatsapp"] = lien_whatsapp


# ---------- Filtres d'affichage ----------
@app.template_filter("masque")
def masque(numero):
    """Cache le numéro de carte sauf les 3 derniers caractères."""
    if not numero:
        return "non lisible"
    if len(numero) <= 3:
        return numero
    return "•" * (len(numero) - 3) + numero[-3:]


@app.template_filter("jour")
def jour(iso):
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%d/%m/%Y")
    except (ValueError, TypeError):
        return iso


# ---------- Recherche ----------
def clause_recherche(q):
    where = "statut = 'trouvee'"
    params = []
    for mot in normaliser(q).split()[:6]:
        mot = mot.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where += " AND recherche LIKE ? ESCAPE '\\'"
        params.append(f"%{mot}%")
    return where, params


# ---------- Pages publiques ----------
@app.route("/style.css")
def style_css():
    rep = Response(CSS, mimetype="text/css")
    rep.headers["Cache-Control"] = "public, max-age=2592000"  # reste en cache
    return rep


@app.route("/")
def accueil():
    q = request.args.get("q", "").strip()[:80]
    where, params = clause_recherche(q)
    total = db().execute(f"SELECT COUNT(*) FROM cartes WHERE {where}", params).fetchone()[0]
    pages = max(1, -(-total // PAR_PAGE))
    page = min(max(1, request.args.get("page", 1, type=int)), pages)
    cartes = db().execute(
        f"SELECT id, nom, numero, ufr, lieu, date_trouvee FROM cartes WHERE {where} "
        "ORDER BY date_trouvee DESC, id DESC LIMIT ? OFFSET ?",
        params + [PAR_PAGE, (page - 1) * PAR_PAGE],
    ).fetchall()
    return render_template("accueil.html", q=q, cartes=cartes, total=total,
                           page=page, pages=pages)


@app.route("/declarer", methods=["GET", "POST"])
def declarer():
    champs = {k: "" for k in ("nom", "numero", "ufr", "lieu", "finder_nom", "finder_tel", "remarque")}
    champs["date_trouvee"] = date.today().isoformat()
    erreurs = []
    if request.method == "POST":
        # Champ piège : invisible pour les humains, rempli par les robots
        if request.form.get("site_web"):
            flash("Merci ! La carte est publiée.", "ok")
            return redirect(url_for("accueil"))
        for k in list(champs):
            champs[k] = request.form.get(k, "").strip()[:300 if k == "remarque" else 120]
        if len(champs["nom"]) < 3:
            erreurs.append("Écris le nom complet tel qu'il apparaît sur la carte.")
        if not champs["lieu"]:
            erreurs.append("Indique où tu as trouvé la carte.")
        if len(chiffres(champs["finder_tel"])) < 9:
            erreurs.append("Entre un numéro de téléphone valide (9 chiffres au moins).")
        try:
            if datetime.strptime(champs["date_trouvee"], "%Y-%m-%d").date() > date.today():
                erreurs.append("La date ne peut pas être dans le futur.")
        except ValueError:
            erreurs.append("La date n'est pas valide.")
        if not erreurs and trop_d_essais("declarer", 8, 3600):
            erreurs.append("Trop de cartes publiées en peu de temps. Réessaie dans une heure.")
        if not erreurs:
            # Évite les doublons si le formulaire est envoyé deux fois
            doublon = db().execute(
                "SELECT id FROM cartes WHERE nom=? AND finder_tel=? AND date_trouvee=? "
                "AND statut='trouvee'",
                (champs["nom"], champs["finder_tel"], champs["date_trouvee"]),
            ).fetchone()
            if doublon:
                return redirect(url_for("carte", carte_id=doublon["id"]))
            cur = db().execute(
                """INSERT INTO cartes (nom, numero, ufr, lieu, date_trouvee, finder_nom,
                   finder_tel, remarque, cree_le, recherche) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (champs["nom"], champs["numero"], champs["ufr"], champs["lieu"],
                 champs["date_trouvee"], champs["finder_nom"], champs["finder_tel"],
                 champs["remarque"], datetime.now().isoformat(timespec="seconds"),
                 construire_recherche(champs["nom"], champs["numero"], champs["ufr"])),
            )
            db().commit()
            noter("declarer")
            flash("Merci ! La carte est publiée, son propriétaire pourra te contacter.", "ok")
            return redirect(url_for("carte", carte_id=cur.lastrowid))
    return render_template("declarer.html", c=champs, erreurs=erreurs,
                           aujourdhui=date.today().isoformat())


@app.route("/carte/<int:carte_id>")
def carte(carte_id):
    # Le numéro de téléphone n'est lu que pour l'administrateur
    colonnes = "*" if session.get("admin") else (
        "id, nom, numero, ufr, lieu, date_trouvee, finder_nom, remarque, statut")
    c = db().execute(f"SELECT {colonnes} FROM cartes WHERE id = ?", (carte_id,)).fetchone()
    if c is None:
        abort(404)
    return render_template("carte.html", c=c)


@app.post("/carte/<int:carte_id>/contacter")
def contacter(carte_id):
    """Envoie vers WhatsApp sans jamais afficher le numéro dans la page."""
    if not autorise("contact", 20, 3600):
        abort(429)
    c = db().execute(
        "SELECT nom, finder_tel FROM cartes WHERE id=? AND statut='trouvee'", (carte_id,)
    ).fetchone()
    if c is None:
        abort(404)
    message = (f"Bonjour, je suis propriétaire de la carte d'étudiant au nom de {c['nom']} "
               "publiée sur Cartes retrouvées UIDT. Où et quand puis-je la récupérer ?")
    return redirect(lien_whatsapp(c["finder_tel"]) + "?text=" + quote(message))


# ---------- Administration ----------
def admin_requis():
    if not session.get("admin"):
        abort(403)


@app.route("/admin", methods=["GET", "POST"])
def admin():
    if request.method == "POST" and not session.get("admin"):
        if trop_d_essais("login", 5, 900):
            abort(429)
        saisi = request.form.get("mot_de_passe", "")
        if secrets.compare_digest(saisi.encode(), ADMIN_PASSWORD.encode()):
            session.clear()
            session["admin"] = True
            session.permanent = True
            return redirect(url_for("admin"))
        noter("login", 900)
        flash("Mot de passe incorrect.", "erreur")
    if not session.get("admin"):
        return render_template("admin_connexion.html")
    cartes = db().execute(
        "SELECT * FROM cartes ORDER BY statut, id DESC LIMIT 500").fetchall()
    nb_trouvees = db().execute(
        "SELECT COUNT(*) FROM cartes WHERE statut='trouvee'").fetchone()[0]
    return render_template("admin.html", cartes=cartes, nb_trouvees=nb_trouvees)


@app.post("/admin/deconnexion")
def deconnexion():
    session.clear()
    return redirect(url_for("accueil"))


@app.post("/admin/carte/<int:carte_id>/rendue")
def marquer_rendue(carte_id):
    admin_requis()
    db().execute("UPDATE cartes SET statut='rendue' WHERE id=?", (carte_id,))
    db().commit()
    flash("Carte marquée comme rendue.", "ok")
    return redirect(url_for("admin"))


@app.post("/admin/carte/<int:carte_id>/supprimer")
def supprimer(carte_id):
    admin_requis()
    db().execute("DELETE FROM cartes WHERE id=?", (carte_id,))
    db().commit()
    flash("Annonce supprimée.", "ok")
    return redirect(url_for("admin"))


@app.get("/admin/export")
def exporter():
    """Télécharge toutes les cartes (sauvegarde JSON)."""
    admin_requis()
    lignes = db().execute("SELECT * FROM cartes ORDER BY id").fetchall()
    donnees = [{k: l[k] for k in CHAMPS_SAUVEGARDE} for l in lignes]
    return Response(
        json.dumps(donnees, ensure_ascii=False, indent=2),
        mimetype="application/json",
        headers={"Content-Disposition": "attachment; filename=cartes-sauvegarde.json"},
    )


@app.post("/admin/import")
def importer():
    """Remet des cartes depuis une sauvegarde JSON (sans créer de doublons)."""
    admin_requis()
    fichier = request.files.get("sauvegarde")
    if fichier is None or not fichier.filename:
        flash("Choisis d'abord un fichier de sauvegarde.", "erreur")
        return redirect(url_for("admin"))
    try:
        donnees = json.loads(fichier.read().decode("utf-8"))
        if not isinstance(donnees, list):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        flash("Fichier de sauvegarde invalide.", "erreur")
        return redirect(url_for("admin"))
    ajoutees = 0
    for d in donnees[:5000]:
        if not isinstance(d, dict):
            continue
        v = {k: str(d.get(k) or "").strip()[:300] for k in CHAMPS_SAUVEGARDE}
        if not v["nom"] or not v["finder_tel"]:
            continue
        v["statut"] = "rendue" if v["statut"] == "rendue" else "trouvee"
        v["lieu"] = v["lieu"] or "—"
        try:
            datetime.strptime(v["date_trouvee"], "%Y-%m-%d")
        except ValueError:
            v["date_trouvee"] = date.today().isoformat()
        v["cree_le"] = v["cree_le"] or datetime.now().isoformat(timespec="seconds")
        deja = db().execute(
            "SELECT 1 FROM cartes WHERE nom=? AND finder_tel=? AND cree_le=?",
            (v["nom"], v["finder_tel"], v["cree_le"]),
        ).fetchone()
        if deja:
            continue
        v["recherche"] = construire_recherche(v["nom"], v["numero"], v["ufr"])
        colonnes = list(CHAMPS_SAUVEGARDE) + ["recherche"]
        db().execute(
            f"INSERT INTO cartes ({','.join(colonnes)}) VALUES ({','.join('?' * len(colonnes))})",
            [v[k] for k in colonnes],
        )
        ajoutees += 1
    db().commit()
    flash(f"{ajoutees} carte(s) remise(s) en ligne.", "ok")
    return redirect(url_for("admin"))


# ---------- Erreurs ----------
def page_erreur(code, titre, texte):
    return render_template("erreur.html", titre=titre, texte=texte), code


@app.errorhandler(400)
def e400(_e):
    return page_erreur(400, "Formulaire expiré", "Recharge la page puis réessaie.")


@app.errorhandler(403)
def e403(_e):
    return page_erreur(403, "Accès refusé", "Connecte-toi d'abord à l'espace d'administration.")


@app.errorhandler(404)
def e404(_e):
    return page_erreur(404, "Page introuvable",
                       "Cette page n'existe pas ou la carte a été supprimée.")


@app.errorhandler(413)
def e413(_e):
    return page_erreur(413, "Fichier trop gros", "Le fichier dépasse 2 Mo.")


@app.errorhandler(429)
def e429(_e):
    return page_erreur(429, "Trop de demandes", "Attends quelques minutes puis réessaie.")


@app.errorhandler(500)
def e500(_e):
    return page_erreur(500, "Une erreur est survenue",
                       "Ce n'est pas de ta faute. Réessaie dans un instant.")


init_db()

if __name__ == "__main__":
    # Le mode debug n'est actif que si tu le demandes : FLASK_DEBUG=1 python app.py
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1",
            port=int(os.environ.get("PORT", 5000)))
