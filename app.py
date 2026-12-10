import hmac
import os
import re
import sqlite3
import unicodedata
from datetime import date
from pathlib import Path

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFError, CSRFProtect

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
INSTANCE_DIR.mkdir(exist_ok=True)

database_path = Path(os.environ.get("DATABASE_PATH", str(INSTANCE_DIR / "cartes_uidt.sqlite3")))
database_path.parent.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY", "cle-dev-a-remplacer"),
    DATABASE=str(database_path),
    MAX_CONTENT_LENGTH=16 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
)

csrf = CSRFProtect(app)
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=["200 per day", "50 per hour"],
    storage_uri=os.environ.get("RATELIMIT_STORAGE_URI", "memory://"),
)


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    with sqlite3.connect(app.config["DATABASE"]) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS annonces (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nom TEXT NOT NULL,
                numero TEXT,
                filiere TEXT,
                lieu TEXT NOT NULL,
                date_trouvee TEXT,
                contact_prenom TEXT,
                telephone TEXT NOT NULL,
                precision TEXT,
                statut TEXT NOT NULL DEFAULT 'en_attente',
                cree_le TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.commit()


init_db()


def normaliser(texte):
    texte = unicodedata.normalize("NFD", texte or "")
    texte = "".join(c for c in texte if unicodedata.category(c) != "Mn")
    return texte.casefold()


def masquer_numero(numero):
    if not numero:
        return "Non renseigné"
    chiffres = re.sub(r"\D", "", numero)
    if not chiffres:
        return "Non renseigné"
    return f"•••• {chiffres[-3:]}"


app.jinja_env.filters["masquer_numero"] = masquer_numero


def is_admin():
    return session.get("admin_authenticated") is True


def admin_required():
    if not is_admin():
        return redirect(url_for("admin_connexion"))
    return None


@app.route("/")
@limiter.limit("60 per minute")
def accueil():
    recherche = request.args.get("q", "").strip()
    db = get_db()
    annonces = db.execute(
        "SELECT * FROM annonces WHERE statut = 'en_attente' ORDER BY id DESC"
    ).fetchall()

    if recherche:
        mots = normaliser(recherche).split()
        annonces = [
            annonce for annonce in annonces
            if all(
                mot in normaliser(
                    f"{annonce['nom']} {annonce['numero'] or ''} {annonce['filiere'] or ''}"
                )
                for mot in mots
            )
        ]

    return render_template("accueil.html", annonces=annonces, recherche=recherche, nombre=len(annonces))


@app.route("/declarer", methods=["GET", "POST"])
@limiter.limit("5 per hour")
def declarer():
    if request.method == "GET":
        return render_template("declarer.html", values={}, errors={}, today=date.today().isoformat())

    values = {
        "nom": request.form.get("nom", "").strip(),
        "numero": request.form.get("numero", "").strip(),
        "filiere": request.form.get("filiere", "").strip(),
        "lieu": request.form.get("lieu", "").strip(),
        "date_trouvee": request.form.get("date_trouvee", "").strip(),
        "contact_prenom": request.form.get("contact_prenom", "").strip(),
        "telephone": request.form.get("telephone", "").strip(),
        "precision": request.form.get("precision", "").strip(),
    }
    errors = {}

    if request.form.get("website", "").strip():
        abort(400)

    lettres = re.findall(r"[^\W\d_]", values["nom"], flags=re.UNICODE)
    if len(lettres) < 3:
        errors["nom"] = "Le nom doit contenir au moins 3 lettres."
    if not values["lieu"]:
        errors["lieu"] = "Indiquez où la carte a été trouvée."

    nombre_chiffres = len(re.sub(r"\D", "", values["telephone"]))
    if nombre_chiffres < 9:
        errors["telephone"] = "Le téléphone doit contenir au moins 9 chiffres."

    if values["date_trouvee"]:
        try:
            date_saisie = date.fromisoformat(values["date_trouvee"])
            if date_saisie > date.today():
                errors["date_trouvee"] = "La date ne peut pas être dans le futur."
        except ValueError:
            errors["date_trouvee"] = "La date indiquée n'est pas valide."

    if errors:
        return render_template("declarer.html", values=values, errors=errors, today=date.today().isoformat()), 400

    db = get_db()
    db.execute("""
        INSERT INTO annonces
            (nom, numero, filiere, lieu, date_trouvee, contact_prenom, telephone, precision)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        values["nom"], values["numero"] or None, values["filiere"] or None,
        values["lieu"], values["date_trouvee"] or None,
        values["contact_prenom"] or None, values["telephone"], values["precision"] or None,
    ))
    db.commit()

    flash("Merci ! L'annonce de la carte a été publiée.", "success")
    return redirect(url_for("accueil"))


@app.route("/carte/<int:annonce_id>")
@limiter.limit("30 per minute")
def carte(annonce_id):
    annonce = get_db().execute(
        "SELECT * FROM annonces WHERE id = ? AND statut = 'en_attente'", (annonce_id,)
    ).fetchone()
    if annonce is None:
        abort(404)

    telephone_chiffres = re.sub(r"\D", "", annonce["telephone"])
    whatsapp = telephone_chiffres
    if len(whatsapp) == 9:
        whatsapp = "221" + whatsapp

    return render_template("carte.html", annonce=annonce, telephone_chiffres=telephone_chiffres, whatsapp=whatsapp)


@app.route("/admin", methods=["GET"])
def admin():
    if not is_admin():
        return redirect(url_for("admin_connexion"))
    annonces = get_db().execute("SELECT * FROM annonces ORDER BY id DESC").fetchall()
    return render_template("admin.html", annonces=annonces)


@app.route("/admin/connexion", methods=["GET", "POST"])
@limiter.limit("5 per minute")
def admin_connexion():
    if is_admin():
        return redirect(url_for("admin"))

    erreur = None
    if request.method == "POST":
        mot_de_passe = request.form.get("mot_de_passe", "")
        mot_de_passe_configure = os.environ.get("ADMIN_PASSWORD", "")
        if mot_de_passe_configure and hmac.compare_digest(mot_de_passe, mot_de_passe_configure):
            session.clear()
            session["admin_authenticated"] = True
            return redirect(url_for("admin"))
        erreur = "Mot de passe incorrect, ou mot de passe administrateur non configuré."

    return render_template("admin_connexion.html", erreur=erreur)


@app.route("/admin/<int:annonce_id>/rendre", methods=["POST"])
def marquer_rendue(annonce_id):
    redirection = admin_required()
    if redirection:
        return redirection
    db = get_db()
    db.execute("UPDATE annonces SET statut = 'rendue' WHERE id = ?", (annonce_id,))
    db.commit()
    flash("L'annonce a été marquée comme rendue.", "success")
    return redirect(url_for("admin"))


@app.route("/admin/<int:annonce_id>/supprimer", methods=["POST"])
def supprimer_annonce(annonce_id):
    redirection = admin_required()
    if redirection:
        return redirection
    db = get_db()
    db.execute("DELETE FROM annonces WHERE id = ?", (annonce_id,))
    db.commit()
    flash("L'annonce a été supprimée.", "success")
    return redirect(url_for("admin"))


@app.route("/admin/deconnexion", methods=["POST"])
def admin_deconnexion():
    session.clear()
    return redirect(url_for("accueil"))


@app.errorhandler(CSRFError)
def csrf_error(_error):
    return render_template("erreur.html", titre="Formulaire expiré", message="Rechargez la page puis réessayez."), 400


@app.errorhandler(404)
def page_introuvable(_error):
    return render_template("erreur.html", titre="Page introuvable", message="Cette page ou cette annonce n'existe pas."), 404


@app.errorhandler(429)
def trop_de_requetes(_error):
    return render_template("erreur.html", titre="Veuillez patienter", message="Trop de requêtes ont été envoyées. Réessayez dans quelques instants."), 429


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
