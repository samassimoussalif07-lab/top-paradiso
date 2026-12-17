import streamlit as st
import pandas as pd
import requests
from datetime import datetime, date, time, timedelta
from fpdf import FPDF
import uuid
import pytz
import urllib.parse
import json
import os
import re
import html
import hmac
import hashlib
import secrets as secrets_mod
import sqlite3
import threading
import time as time_mod

try:
    import plotly.express as px
    HAS_PLOTLY = True
except ImportError:
    HAS_PLOTLY = False

import extra_streamlit_components as stx


# =====================================================================
# CONFIGURATION
# =====================================================================
# ---------------------------------------------------------------------
# IMAGES DE LA RÉSIDENCE (dossier assets/ du dépôt GitHub)
# ---------------------------------------------------------------------
DOSSIER_APP = os.path.dirname(os.path.abspath(__file__))


def _image(nom: str):
    """Chemin d'une image du dossier assets/, ou None si le fichier n'est pas dans le dépôt."""
    chemin = os.path.join(DOSSIER_APP, "assets", nom)
    return chemin if os.path.exists(chemin) else None


LOGO_APP = _image("logo_paradiso.png")         # logo complet (page de connexion, menu latéral)
ICONE_APP = _image("icone_paradiso.png")       # icône carrée (onglet du navigateur)
LOGO_PDF = _image("logo_pdf.jpg")              # logo sur fond blanc pour les PDF imprimés
PHOTO_CHAMBRE = _image("chambre.jpg")          # photo d'une chambre (page de connexion)

st.set_page_config(page_title="Résidence PARADISO - Gestion", page_icon=ICONE_APP or "🏢", layout="wide")


def _secret(cle: str, defaut: str = "") -> str:
    """Lit une valeur dans st.secrets (Streamlit Cloud > Settings > Secrets, ou .streamlit/secrets.toml en local)."""
    try:
        return str(st.secrets[cle]).strip()
    except Exception:
        return defaut


# ---------------------------------------------------------------------
# SECRETS OBLIGATOIRES : plus aucun mot de passe ni adresse SheetDB écrit dans le code.
# Sans eux, l'application affiche une page d'installation au lieu de démarrer.
# ---------------------------------------------------------------------
_manquants = []
if not _secret("API_URL").startswith("https://"):
    _manquants.append("API_URL (adresse de votre API SheetDB)")
if len(_secret("ADMIN_PASSWORD")) < 8:
    _manquants.append("ADMIN_PASSWORD (8 caractères minimum)")
if len(_secret("COOKIE_SECRET")) < 32:
    _manquants.append("COOKIE_SECRET (32 caractères minimum)")

if _manquants:
    st.title("🔧 Installation – Résidence PARADISO")
    st.error("L'application ne peut pas démarrer : il manque des réglages secrets.\n\n"
             + "\n".join(f"- {m}" for m in _manquants))
    st.markdown(
        "**Où les mettre ?**\n"
        "- **Streamlit Cloud** : page de l'application › ⋮ › *Settings* › *Secrets*, collez le modèle ci-dessous puis *Save*.\n"
        "- **En local** : créez le fichier `.streamlit/secrets.toml` à côté du programme "
        "(et ne l'envoyez jamais sur GitHub : ajoutez-le à `.gitignore`).\n\n"
        "Modèle à compléter (la clé de cookie ci-dessous vient d'être générée au hasard pour vous) :")
    st.code(
        'API_URL = "https://sheetdb.io/api/v1/VOTRE_IDENTIFIANT"\n'
        'SHEETDB_TOKEN = ""            # recommandé : SheetDB > votre API > Security > Bearer token\n'
        'ADMIN_PASSWORD = "un-mot-de-passe-long-et-unique"\n'
        'ADMIN_NOM = "Direction"\n'
        f'COOKIE_SECRET = "{secrets_mod.token_hex(32)}"\n', language="toml")
    st.info("Après avoir changé un mot de passe qui était écrit dans l'ancien code, pensez aussi à "
            "régénérer l'adresse SheetDB si le code a été partagé : l'ancienne adresse donnait accès à toutes les données.")
    st.stop()


CONFIG = {
    "API_URL": _secret("API_URL"),
    "API_TOKEN": _secret("SHEETDB_TOKEN"),
    # Valeurs par défaut : modifiables ensuite dans ⚙️ ADMINISTRATION > Tarifs
    "PRIX_NUITEE": 15000,
    "TAUX_COMMISSION": 0.10,
    "APPARTEMENTS": ["Appart A1", "Appart A2", "Appart A3", "Appart A4"],
    "TZ_BF": pytz.timezone("Africa/Ouagadougou"),
    "TEL_RESIDENCE": "+226 64 35 35 50",
}

# Compte de secours de la Direction (identifiant « admin ») : son mot de passe est dans les Secrets.
# Les autres comptes (un par employé) sont créés dans ⚙️ ADMINISTRATION > Utilisateurs.
SUPER_ADMIN = {"login": "admin", "nom": _secret("ADMIN_NOM", "Direction"), "role": "admin",
               "mdp": _secret("ADMIN_PASSWORD"), "actif": True, "a_changer": False, "super": True}
COOKIE_SECRET = _secret("COOKIE_SECRET")
COOKIE_JOURS = 30

MODES_PAIEMENT = ["Espèces", "Orange Money", "Moov Money", "Wave"]
PIECES = ["CNI", "Passeport", "Permis", "Carte Séjour"]

# Cycle de vie d'un séjour :
#   Réservé  -> (la veille : « toujours d'actualité ? ») -> Confirmé -> (arrivée) En cours -> Terminé
#   Réservé / Confirmé -> Annulé (l'appartement redevient libre)
STATUTS_RESA = ("Réservé", "Confirmé")
STATUTS_ACTIFS = ("En cours",) + STATUTS_RESA          # bloquent l'appartement pour leurs dates
STATUTS_HORS_CA = ("Réservé", "Confirmé", "Annulé")    # ne comptent pas dans le chiffre d'affaires
STATUTS_SEJOUR = ["En cours", "Réservé", "Confirmé", "Terminé", "Annulé"]
DECONNEXION_AUTO_DEFAUT = 60  # minutes d'inactivité avant déconnexion (réglable dans ADMINISTRATION)

MOIS_FR = {
    "01": "JANVIER", "02": "FEVRIER", "03": "MARS", "04": "AVRIL",
    "05": "MAI", "06": "JUIN", "07": "JUILLET", "08": "AOUT",
    "09": "SEPTEMBRE", "10": "OCTOBRE", "11": "NOVEMBRE", "12": "DECEMBRE",
}

PAGES = [
    "🏠 Tableau de bord",
    "📝 Enregistrement Client",
    "🗂️ Historique des Séjours",
    "🛠️ Dépenses & Maintenance",
    "⚙️ ADMINISTRATION",
    "📈 RAPPORT PDF",
    "💬 Messagerie Interne",
]

DB_PATH = "residence_data.db"
ID_SCANS_DIR = "id_scans"
CHAT_DB_PATH = "chat_db.json"
CHAT_MEDIA_DIR = "chat_media"
NOTIFICATION_OCCUPATION_FILE = "notifications_occupation.json"

for _dossier in (ID_SCANS_DIR, CHAT_MEDIA_DIR):
    os.makedirs(_dossier, exist_ok=True)


# =====================================================================
# PETITS OUTILS
# =====================================================================
def maintenant() -> datetime:
    return datetime.now(CONFIG["TZ_BF"])


def aujourdhui() -> date:
    return maintenant().date()


def fmt_f(valeur, suffixe: str = " F CFA") -> str:
    """Formate un montant : 1234567 -> '1 234 567 F CFA'."""
    try:
        return f"{float(valeur):,.0f}".replace(",", " ") + suffixe
    except Exception:
        return f"0{suffixe}"


def num(valeur, defaut: float = 0.0) -> float:
    """Convertit proprement une valeur (texte SheetDB, None, '15 000', '1,5') en nombre."""
    try:
        if valeur is None or (isinstance(valeur, float) and pd.isna(valeur)):
            return defaut
        return float(str(valeur).replace(" ", "").replace(",", "."))
    except Exception:
        return defaut


def parse_date(valeur, defaut=None):
    try:
        return datetime.strptime(str(valeur).strip()[:10], "%Y-%m-%d").date()
    except Exception:
        return defaut


def statut_effectif(row) -> str:
    """Statut réel d'un séjour. Les anciennes fiches « En cours » dont l'arrivée est future
    (avant cette version) sont traitées comme des réservations."""
    statut = str(row.get("Statut", "") or "").strip()
    if statut == "En cours":
        d_ent = parse_date(row.get("Date_Entree"))
        if d_ent and d_ent > aujourdhui():
            return "Réservé"
    return statut


def est_paye(valeur) -> bool:
    return str(valeur).strip().lower() in ("payé", "paye")


def esc(texte) -> str:
    """Échappe le texte saisi par l'utilisateur avant de l'insérer dans du HTML."""
    return html.escape(str(texte))


def pause_et_relancer(secondes: float = 0, message: str = None):
    """Rafraîchit l'écran tout de suite. Le message de confirmation est mémorisé puis affiché après
    le rafraîchissement (st.toast). Avant : st.success + pause d'une seconde + rafraîchissement, ce qui
    faisait disparaître des éléments en pleine mise à jour de la page -> erreur « removeChild »."""
    if message:
        st.session_state["_flash"] = message
    st.cache_data.clear()
    st.rerun()


def filtrer_recherche(df: pd.DataFrame, requete: str) -> pd.DataFrame:
    """Recherche texte simple (sans expression régulière : '+226...' ne plante plus).
    Pour le téléphone, on compare aussi les chiffres seuls : '70 00 00 00' trouve '+22670000000'."""
    if df.empty or not requete:
        return df
    q = requete.strip().lower()
    q_chiffres = re.sub(r"\D", "", q)
    masque = pd.Series(False, index=df.index)
    for col in ("Client_Nom", "Tel_Client", "Appartement", "Piece_Num"):
        if col in df.columns:
            masque |= df[col].astype(str).str.lower().str.contains(q, regex=False, na=False)
    if len(q_chiffres) >= 4 and "Tel_Client" in df.columns:
        masque |= df["Tel_Client"].astype(str).str.replace(r"\D", "", regex=True).str.contains(q_chiffres, regex=False, na=False)
    return df[masque]


def normaliser_tel(indicatif: str, tel: str) -> str:
    """'+226' + '70 00 00 00' -> '+22670000000'. Si le numéro saisi a déjà un '+', on le garde tel quel."""
    tel = re.sub(r"[^\d+]", "", tel or "")
    if tel.startswith("+") or tel.startswith("00"):
        return tel
    return re.sub(r"[^\d+]", "", indicatif or "") + tel


@st.cache_resource
def verrou_sync() -> threading.Lock:
    """Empêche deux utilisateurs de rejouer la file en même temps (sinon : doublons dans SheetDB)."""
    return threading.Lock()


@st.cache_resource
def verrou_fichiers() -> threading.Lock:
    """Protège les fichiers JSON (messagerie, notifications) contre les écritures simultanées."""
    return threading.Lock()


# =====================================================================
# BASE LOCALE SQLITE (OFFLINE-FIRST)
# =====================================================================
COLONNES_SEJOURS = [
    "id", "Client_Nom", "Date_Naissance", "Provenance", "Piece_Type", "Piece_Num", "Tel_Client",
    "Date_Entree", "Date_Sortie", "Raison", "Appartement", "Employe_Nom", "Employe_Tel",
    "Demarcheur_Nom", "Demarcheur_Tel", "Montant_Total", "Commission", "Mois", "Statut",
    "Paiement", "Mode_Paiement", "Piece_Scan_Path",
]
COLONNES_NUM = {"Montant_Total", "Commission"}


def init_sqlite_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS sejours (
            id TEXT PRIMARY KEY, Client_Nom TEXT, Date_Naissance TEXT, Provenance TEXT,
            Piece_Type TEXT, Piece_Num TEXT, Tel_Client TEXT, Date_Entree TEXT, Date_Sortie TEXT,
            Raison TEXT, Appartement TEXT, Employe_Nom TEXT, Employe_Tel TEXT, Demarcheur_Nom TEXT,
            Demarcheur_Tel TEXT, Montant_Total REAL, Commission REAL, Mois TEXT, Statut TEXT,
            Paiement TEXT, Mode_Paiement TEXT, Piece_Scan_Path TEXT
        )""")
    try:
        c.execute("ALTER TABLE sejours ADD COLUMN Piece_Scan_Path TEXT")
    except Exception:
        pass
    c.execute("""CREATE TABLE IF NOT EXISTS depenses (
            id TEXT PRIMARY KEY, Date TEXT, Motif TEXT, Montant REAL, Appartement TEXT, Mois TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS maintenance (
            Appartement TEXT PRIMARY KEY, Statut TEXT, Raison TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS cumul_ca_corrections (
            Mois TEXT PRIMARY KEY, Cumul REAL, Note TEXT, Date_Modif TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS sync_queue (
            qid INTEGER PRIMARY KEY AUTOINCREMENT, method TEXT, url TEXT, payload TEXT, created TEXT)""")
    # Écritures refusées définitivement par SheetDB (erreur 4xx) : mises de côté pour ne pas bloquer la file
    c.execute("""CREATE TABLE IF NOT EXISTS sync_rejets (
            qid INTEGER PRIMARY KEY, method TEXT, url TEXT, payload TEXT, created TEXT, code INTEGER, erreur TEXT)""")
    for nom_table, (cle_prim, cols) in TABLES_GENERIQUES.items():
        c.execute(f"CREATE TABLE IF NOT EXISTS {nom_table} ("
                  + ", ".join(f"{col} TEXT" + (" PRIMARY KEY" if col == cle_prim else "") for col in cols) + ")")
    conn.commit()
    conn.close()


# Nouvelles feuilles (à créer dans le Google Sheet avec ces en-têtes en ligne 1) : clé primaire, colonnes
TABLES_GENERIQUES = {
    "utilisateurs": ("login", ["login", "nom", "role", "mdp_hash", "actif", "a_changer", "cree_le"]),
    "journal": ("id", ["id", "Date", "Utilisateur", "Action", "Onglet", "Ligne", "Details"]),
    "parametres": ("cle", ["cle", "valeur"]),
}

init_sqlite_db()

TABLES_AUTORISEES = {"sejours", "depenses", "maintenance", "cumul_ca_corrections"} | set(TABLES_GENERIQUES)
CLES_PRIMAIRES = {"sejours": "id", "depenses": "id", "maintenance": "Appartement", "cumul_ca_corrections": "Mois",
                  **{t: cp for t, (cp, _) in TABLES_GENERIQUES.items()}}
CHAMPS_MASQUES = {"mdp_hash"}  # jamais recopiés dans le journal


def _texte(v) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v)


def sync_sqlite_from_df(df: pd.DataFrame, onglet: str, remplacer: bool = False):
    """Copie (INSERT OR REPLACE) les lignes reçues dans la base locale.
    remplacer=True : la table locale devient une copie exacte de SheetDB (les lignes supprimées
    ailleurs disparaissent aussi en local, au lieu de « ressusciter » en mode hors ligne).
    Lève une exception en cas d'échec : l'appelant décide quoi faire."""
    if df is None or df.empty or onglet not in TABLES_AUTORISEES:
        return
    conn = sqlite3.connect(DB_PATH)
    try:
        if remplacer:
            conn.execute(f"DELETE FROM {onglet}")
        for _, row in df.iterrows():
            r = row.to_dict()
            if onglet == "sejours":
                if not str(r.get("id", "")).strip():
                    continue
                valeurs = []
                for col in COLONNES_SEJOURS:
                    if col in COLONNES_NUM:
                        valeurs.append(num(r.get(col)))
                    elif col == "Mode_Paiement":
                        valeurs.append(str(r.get(col) or "Espèces"))
                    else:
                        v = r.get(col, "")
                        valeurs.append("" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v))
                conn.execute(
                    f"INSERT OR REPLACE INTO sejours ({', '.join(COLONNES_SEJOURS)}) "
                    f"VALUES ({', '.join('?' * len(COLONNES_SEJOURS))})", valeurs)
            elif onglet == "depenses":
                if not str(r.get("id", "")).strip():
                    continue
                conn.execute(
                    "INSERT OR REPLACE INTO depenses (id, Date, Motif, Montant, Appartement, Mois) VALUES (?, ?, ?, ?, ?, ?)",
                    (str(r.get("id")), str(r.get("Date", "")), str(r.get("Motif", "")), num(r.get("Montant")),
                     str(r.get("Appartement", "")), str(r.get("Mois", ""))))
            elif onglet == "maintenance":
                if not str(r.get("Appartement", "")).strip():
                    continue
                conn.execute(
                    "INSERT OR REPLACE INTO maintenance (Appartement, Statut, Raison) VALUES (?, ?, ?)",
                    (str(r.get("Appartement")), str(r.get("Statut", "")), str(r.get("Raison", ""))))
            elif onglet in TABLES_GENERIQUES:
                cle_prim, cols = TABLES_GENERIQUES[onglet]
                if not str(r.get(cle_prim, "")).strip():
                    continue
                conn.execute(f"INSERT OR REPLACE INTO {onglet} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                             [_texte(r.get(c)) for c in cols])
            elif onglet == "cumul_ca_corrections":
                if not str(r.get("Mois", "")).strip():
                    continue
                conn.execute(
                    "INSERT OR REPLACE INTO cumul_ca_corrections (Mois, Cumul, Note, Date_Modif) VALUES (?, ?, ?, ?)",
                    (str(r.get("Mois")), num(r.get("Cumul")), str(r.get("Note", "") or ""), str(r.get("Date_Modif", "") or "")))
        conn.commit()  # une seule transaction : en cas d'erreur, rien n'est à moitié écrit
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def charger_sqlite(onglet: str) -> pd.DataFrame:
    if onglet not in TABLES_AUTORISEES:
        return pd.DataFrame()
    conn = sqlite3.connect(DB_PATH)
    try:
        return pd.read_sql_query(f"SELECT * FROM {onglet}", conn)
    except Exception:
        return pd.DataFrame()
    finally:
        conn.close()


# =====================================================================
# SYNCHRONISATION SHEETDB (avec file d'attente hors ligne)
# =====================================================================
@st.cache_resource
def session_api() -> requests.Session:
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    if CONFIG["API_TOKEN"]:
        s.headers.update({"Authorization": f"Bearer {CONFIG['API_TOKEN']}"})
    return s


# Résultats possibles d'un envoi
ENVOI_OK, ENVOI_A_REESSAYER, ENVOI_REJETE = "ok", "reessayer", "rejete"


def _envoyer_api(method: str, url: str, payload=None) -> tuple:
    """Envoie une requête à SheetDB. Retourne (statut, réponse, code HTTP).
    - ENVOI_OK : 2xx (ou DELETE d'une ligne déjà absente)
    - ENVOI_A_REESSAYER : réseau coupé, délai dépassé, 5xx, 429 (quota) -> on garde en file
    - ENVOI_REJETE : autre 4xx -> la requête est invalide, la renvoyer ne servira jamais à rien"""
    try:
        r = session_api().request(method, url, json=payload, timeout=8)
    except Exception:
        return ENVOI_A_REESSAYER, None, None
    if 200 <= r.status_code < 300 or (method == "DELETE" and r.status_code == 404):
        return ENVOI_OK, r, r.status_code
    if r.status_code == 429 or r.status_code >= 500:
        return ENVOI_A_REESSAYER, r, r.status_code
    return ENVOI_REJETE, r, r.status_code


def nb_en_attente() -> int:
    conn = sqlite3.connect(DB_PATH)
    try:
        return conn.execute("SELECT COUNT(*) FROM sync_queue").fetchone()[0]
    except Exception:
        return 0
    finally:
        conn.close()


def nb_rejets() -> int:
    conn = sqlite3.connect(DB_PATH)
    try:
        return conn.execute("SELECT COUNT(*) FROM sync_rejets").fetchone()[0]
    except Exception:
        return 0
    finally:
        conn.close()


def _mettre_en_attente(method: str, url: str, payload):
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute(
            "INSERT INTO sync_queue (method, url, payload, created) VALUES (?, ?, ?, ?)",
            (method, url, json.dumps(payload, ensure_ascii=False, default=str),
             maintenant().strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()
    finally:
        conn.close()


def rejouer_file_attente() -> int:
    """Renvoie les écritures en attente dans l'ordre. S'arrête au premier échec réseau.
    Une écriture refusée définitivement (4xx) est déplacée dans sync_rejets pour ne pas bloquer les suivantes.
    Retourne le nombre restant (-1 en cas d'erreur)."""
    verrou = verrou_sync()
    if not verrou.acquire(blocking=False):
        return nb_en_attente()  # un autre utilisateur est déjà en train de synchroniser
    conn = sqlite3.connect(DB_PATH)
    try:
        rows = conn.execute("SELECT qid, method, url, payload, created FROM sync_queue ORDER BY qid").fetchall()
        for qid, method, url, payload, created in rows:
            statut, rep, code = _envoyer_api(method, url, json.loads(payload) if payload else None)
            if statut == ENVOI_A_REESSAYER:
                break
            if statut == ENVOI_REJETE:
                conn.execute(
                    "INSERT OR REPLACE INTO sync_rejets (qid, method, url, payload, created, code, erreur) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (qid, method, url, payload, created, code, (rep.text[:500] if rep is not None else "")))
            conn.execute("DELETE FROM sync_queue WHERE qid = ?", (qid,))
            conn.commit()
        return conn.execute("SELECT COUNT(*) FROM sync_queue").fetchone()[0]
    except Exception:
        return -1
    finally:
        conn.close()
        verrou.release()


def _ecrire_api(method: str, url: str, payload, silencieux: bool = False) -> bool:
    """Écrit vers SheetDB en respectant l'ordre de la file. Met en attente si échec."""
    if nb_en_attente() > 0:
        _mettre_en_attente(method, url, payload)
        envoye = rejouer_file_attente() == 0
    else:
        statut, _, code = _envoyer_api(method, url, payload)
        envoye = statut == ENVOI_OK
        if statut == ENVOI_A_REESSAYER:
            _mettre_en_attente(method, url, payload)
        elif statut == ENVOI_REJETE:
            if silencieux:
                return False
            st.error(f"❌ SheetDB a refusé l'enregistrement (erreur {code}). La donnée est gardée en local ; "
                     "vérifiez les colonnes de la feuille Google.")
            return False
    if not envoye and not silencieux:
        st.toast("⚠️ SheetDB indisponible : enregistré en local, synchronisation automatique au retour du réseau.", icon="📴")
    return envoye


@st.cache_data(ttl=5, show_spinner=False)
def charger(onglet: str) -> pd.DataFrame:
    # Tant que des écritures locales ne sont pas remontées, la base locale fait foi
    if nb_en_attente() > 0 and rejouer_file_attente() != 0:
        return charger_sqlite(onglet)
    try:
        r = session_api().get(f"{CONFIG['API_URL']}?sheet={onglet}", timeout=8)
        if r.status_code == 200 and isinstance(r.json(), list):
            df = pd.DataFrame(r.json())
            try:
                # Copie exacte seulement si personne n'a mis d'écriture en file entre-temps
                sync_sqlite_from_df(df, onglet, remplacer=nb_en_attente() == 0)
            except Exception:
                pass
            return df
    except Exception:
        pass
    return charger_sqlite(onglet)


# ---------------------------------------------------------------------
# JOURNAL DES MODIFICATIONS : qui a fait quoi, quand, avec les valeurs avant → après
# ---------------------------------------------------------------------
def utilisateur_courant() -> str:
    nom, login = st.session_state.get("user_name", ""), st.session_state.get("login", "")
    return f"{nom} ({login})" if login else (nom or "Système")


def journaliser(action: str, onglet: str, ligne_id, details: str = ""):
    """Ajoute une entrée au journal (local + SheetDB). Ne bloque jamais l'action en cas d'échec."""
    entree = {"id": f"LOG-{maintenant():%Y%m%d%H%M%S}-{uuid.uuid4().hex[:4].upper()}",
              "Date": maintenant().strftime("%Y-%m-%d %H:%M:%S"), "Utilisateur": utilisateur_courant(),
              "Action": action, "Onglet": onglet, "Ligne": str(ligne_id or ""), "Details": str(details)[:1500]}
    try:
        sync_sqlite_from_df(pd.DataFrame([entree]), "journal")
        _ecrire_api("POST", f"{CONFIG['API_URL']}?sheet=journal", {"data": [entree]}, silencieux=True)
    except Exception:
        pass


def lire_ligne_locale(onglet: str, colonne_id: str, valeur_id) -> dict:
    if onglet not in TABLES_AUTORISEES or colonne_id not in colonnes_table(onglet):
        return {}
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        r = conn.execute(f"SELECT * FROM {onglet} WHERE {colonne_id} = ?", (str(valeur_id),)).fetchone()
        return dict(r) if r else {}
    except Exception:
        return {}
    finally:
        conn.close()


def _differe(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) > 1e-6
    except (TypeError, ValueError):
        return _texte(a).strip() != _texte(b).strip()


def _fmt_val(champ: str, v) -> str:
    if champ in CHAMPS_MASQUES:
        return "••••"
    t = _texte(v).strip()
    try:
        f = float(t)
        return f"{f:,.0f}".replace(",", " ") if f.is_integer() else t
    except ValueError:
        return t or "∅"


def resume_ligne(onglet: str, ligne: dict) -> str:
    """Description lisible d'une ligne pour le journal."""
    g = lambda k: _fmt_val(k, ligne.get(k))
    if onglet == "sejours":
        return (f"{g('Client_Nom')} – {g('Appartement')} – du {g('Date_Entree')} au {g('Date_Sortie')} – "
                f"{g('Montant_Total')} F – {g('Paiement')} ({g('Mode_Paiement')})")
    if onglet == "depenses":
        return f"{g('Date')} – {g('Motif')} – {g('Montant')} F – {g('Appartement')}"
    return " ; ".join(f"{k} = {_fmt_val(k, v)}" for k, v in ligne.items())


def sauver(ligne: dict, onglet: str, action: str = "Création") -> bool:
    try:
        sync_sqlite_from_df(pd.DataFrame([ligne]), onglet)
    except Exception:
        st.error("❌ Échec de l'enregistrement local.")
        return False
    _ecrire_api("POST", f"{CONFIG['API_URL']}?sheet={onglet}", {"data": [ligne]})
    if onglet != "journal":
        journaliser(action, onglet, ligne.get(CLES_PRIMAIRES.get(onglet, "id")), resume_ligne(onglet, ligne))
    return True


def patch_sejour(id_sej: str, patch_data: dict, action: str = "Modification") -> bool:
    return patch_ligne("sejours", "id", id_sej, patch_data, action)


def supprimer_ligne(onglet: str, colonne: str, valeur: str) -> bool:
    if onglet not in TABLES_AUTORISEES or colonne != CLES_PRIMAIRES.get(onglet):
        return False
    avant = lire_ligne_locale(onglet, colonne, valeur)
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute(f"DELETE FROM {onglet} WHERE {colonne} = ?", (valeur,))
        conn.commit()
    except Exception:
        st.error("❌ Échec de la suppression locale.")
        return False
    finally:
        conn.close()
    _ecrire_api("DELETE", f"{CONFIG['API_URL']}/{colonne}/{urllib.parse.quote(str(valeur))}?sheet={onglet}", None)
    journaliser("Suppression", onglet, valeur, resume_ligne(onglet, avant) if avant else "")
    return True


def colonnes_table(onglet: str) -> list:
    if onglet not in TABLES_AUTORISEES:
        return []
    conn = sqlite3.connect(DB_PATH)
    try:
        return [r[1] for r in conn.execute(f"PRAGMA table_info({onglet})").fetchall()]
    finally:
        conn.close()


def patch_ligne(onglet: str, colonne_id: str, valeur_id: str, patch_data: dict, action: str = "Modification") -> bool:
    """Modifie une ligne existante (sans la supprimer) en local puis dans SheetDB, et note avant → après au journal."""
    cols_ok = colonnes_table(onglet)
    cols = [k for k in patch_data if k in cols_ok and k != colonne_id]
    if not cols or colonne_id not in cols_ok:
        return False
    avant = lire_ligne_locale(onglet, colonne_id, valeur_id)
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute(f"UPDATE {onglet} SET {', '.join(f'{k} = ?' for k in cols)} WHERE {colonne_id} = ?",
                     [patch_data[k] for k in cols] + [valeur_id])
        conn.commit()
    except Exception:
        st.error("❌ Échec de la mise à jour locale.")
        return False
    finally:
        conn.close()
    _ecrire_api("PATCH", f"{CONFIG['API_URL']}/{colonne_id}/{urllib.parse.quote(str(valeur_id))}?sheet={onglet}",
                {"data": {k: patch_data[k] for k in cols}})
    changements = [f"{k} : {_fmt_val(k, avant.get(k))} → {_fmt_val(k, patch_data[k])}"
                   for k in cols if not avant or _differe(avant.get(k), patch_data[k])]
    if changements and onglet != "journal":
        prefixe = f"[{avant.get('Client_Nom')}] " if onglet == "sejours" and avant.get("Client_Nom") else ""
        journaliser(action, onglet, valeur_id, prefixe + " ; ".join(changements))
    return True


def remplacer_ligne(onglet: str, ligne: dict, action: str = "Modification") -> bool:
    """Crée ou remplace une ligne identifiée par sa clé primaire (DELETE puis POST côté SheetDB).
    Fonctionne que la ligne existe ou non, y compris quand c'est rejoué plus tard depuis la file hors ligne
    (un PATCH rejoué sur une ligne absente ne ferait rien)."""
    cle_prim = CLES_PRIMAIRES[onglet]
    valeur_id = str(ligne[cle_prim])
    avant = lire_ligne_locale(onglet, cle_prim, valeur_id)
    try:
        sync_sqlite_from_df(pd.DataFrame([ligne]), onglet)
    except Exception:
        st.error("❌ Échec de l'enregistrement local.")
        return False
    _ecrire_api("DELETE", f"{CONFIG['API_URL']}/{cle_prim}/{urllib.parse.quote(valeur_id)}?sheet={onglet}", None)
    _ecrire_api("POST", f"{CONFIG['API_URL']}?sheet={onglet}", {"data": [ligne]})
    changements = [f"{k} : {_fmt_val(k, avant.get(k))} → {_fmt_val(k, v)}"
                   for k, v in ligne.items() if k != cle_prim and _differe(avant.get(k), v)]
    if changements:
        journaliser(action, onglet, valeur_id, " ; ".join(changements))
    return True


def actualiser_maintenance(appartement: str, statut: str, raison: str) -> bool:
    return remplacer_ligne("maintenance", {"Appartement": appartement, "Statut": statut, "Raison": raison},
                           action="Maintenance")



# =====================================================================
# PARAMÈTRES (tarifs par appartement, commission) — modifiables par la Direction
# =====================================================================
def parametres() -> dict:
    df = charger("parametres")
    if df is None or df.empty or "cle" not in df.columns:
        return {}
    return {str(r.get("cle")): _texte(r.get("valeur")) for _, r in df.iterrows()}


def prix_nuitee(appartement: str = None, params: dict = None) -> float:
    """Prix propre à l'appartement s'il est défini, sinon le tarif général, sinon la valeur du code."""
    p = parametres() if params is None else params
    general = num(p.get("PRIX_NUITEE"), CONFIG["PRIX_NUITEE"]) or CONFIG["PRIX_NUITEE"]
    if appartement:
        propre = num(p.get(f"PRIX_NUITEE:{appartement}"), 0)
        if propre > 0:
            return propre
    return general


def taux_commission(params: dict = None) -> float:
    p = parametres() if params is None else params
    pct = num(p.get("TAUX_COMMISSION_PCT"), CONFIG["TAUX_COMMISSION"] * 100)
    return max(0.0, min(pct, 100.0)) / 100


def enregistrer_parametre(cle: str, valeur) -> bool:
    return remplacer_ligne("parametres", {"cle": cle, "valeur": _texte(valeur)}, action="Tarif / paramètre")


# =====================================================================
# COMPTES UTILISATEURS (un compte par employé, mots de passe hachés)
# =====================================================================
def hacher_mdp(mdp: str) -> str:
    """PBKDF2-SHA256 salé : le mot de passe lui-même n'est jamais stocké."""
    sel = secrets_mod.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", mdp.encode(), bytes.fromhex(sel), 200_000).hex()
    return f"pbkdf2${sel}${h}"


def verifier_mdp(mdp: str, stocke: str) -> bool:
    try:
        _, sel, h = str(stocke).split("$", 2)
        calcule = hashlib.pbkdf2_hmac("sha256", mdp.encode(), bytes.fromhex(sel), 200_000).hex()
        return hmac.compare_digest(calcule, h)
    except Exception:
        return False


def mdp_valide(mdp: str) -> str:
    """Retourne un message d'erreur, ou "" si le mot de passe est acceptable."""
    if len(mdp) < 8:
        return "Le mot de passe doit faire au moins 8 caractères."
    if mdp.isdigit() or mdp.isalpha():
        return "Mélangez lettres et chiffres."
    return ""


def lister_utilisateurs() -> pd.DataFrame:
    df = charger("utilisateurs")
    if df is None or df.empty or "login" not in df.columns:
        return pd.DataFrame(columns=TABLES_GENERIQUES["utilisateurs"][1])
    return df


def trouver_compte(login: str):
    """Compte actif ou non correspondant à l'identifiant, ou None. « admin » = compte de secours (Secrets)."""
    login = (login or "").strip().lower()
    if not login:
        return None
    if login == SUPER_ADMIN["login"]:
        return dict(SUPER_ADMIN)
    df = lister_utilisateurs()
    lignes = df[df["login"].astype(str).str.lower() == login]
    if lignes.empty:
        return None
    r = lignes.iloc[0]
    return {"login": login, "nom": _texte(r.get("nom")) or login, "role": "admin" if _texte(r.get("role")) == "admin" else "employe",
            "mdp_hash": _texte(r.get("mdp_hash")), "actif": _texte(r.get("actif")) != "Non",
            "a_changer": _texte(r.get("a_changer")) == "Oui", "super": False}


def verifier_connexion(compte: dict, mdp: str) -> bool:
    if compte.get("super"):
        return hmac.compare_digest(mdp.encode(), compte["mdp"].encode())
    return verifier_mdp(mdp, compte.get("mdp_hash", ""))


def empreinte_compte(compte: dict) -> str:
    """Change dès que le mot de passe change : sert à invalider les anciens cookies."""
    base = compte["mdp"] if compte.get("super") else compte.get("mdp_hash", "")
    return hashlib.sha256(base.encode()).hexdigest()


def changer_mdp(login: str, nouveau: str, a_changer: bool = False, action: str = "Mot de passe changé") -> bool:
    return patch_ligne("utilisateurs", "login", login,
                       {"mdp_hash": hacher_mdp(nouveau), "a_changer": "Oui" if a_changer else "Non"}, action=action)


# =====================================================================
# CALCULS FINANCIERS (prorata des nuitées & cumul)
# =====================================================================
def nuits_dans_mois(d_ent: date, d_sor: date, m_num: int, year: int) -> int:
    """Nombre de nuitées d'un séjour qui tombent dans le mois (une nuit = date du lendemain)."""
    nuits = 0
    curr = d_ent + timedelta(days=1)
    if curr > d_sor:
        curr = d_sor
    while curr <= d_sor:
        if curr.month == m_num and curr.year == year:
            nuits += 1
        curr += timedelta(days=1)
    return nuits


def details_mois(df_s: pd.DataFrame, m_num: int, year: int) -> dict:
    """CA, encaissé, en attente, commissions et lignes de détail d'un mois (au prorata des nuitées)."""
    res = {"ca": 0.0, "ca_paye": 0.0, "ca_attente": 0.0, "comm": 0.0, "lignes": []}
    if df_s is None or df_s.empty:
        return res
    code = f"{m_num:02d}-{year}"
    for _, row in df_s.iterrows():
        if statut_effectif(row) in STATUTS_HORS_CA:
            continue  # une réservation ne compte qu'à partir de l'arrivée du client (check-in)
        d_ent, d_sor = parse_date(row.get("Date_Entree")), parse_date(row.get("Date_Sortie"))
        montant_total, comm_totale = num(row.get("Montant_Total")), num(row.get("Commission"))
        if d_ent and d_sor:
            n = nuits_dans_mois(d_ent, d_sor, m_num, year)
            if n <= 0:
                continue
            total_nuits = max(1, (d_sor - d_ent).days)
            montant = montant_total / total_nuits * n
            comm = comm_totale / total_nuits * n
            dates, nuits_txt = f"Du {d_ent:%d/%m} au {d_sor:%d/%m}", f"{n}/{total_nuits}"
        elif str(row.get("Mois")) == code:
            montant, comm, dates, nuits_txt = montant_total, comm_totale, "Ancien format", "?"
        else:
            continue
        res["ca"] += montant
        res["comm"] += comm
        res["ca_paye" if est_paye(row.get("Paiement")) else "ca_attente"] += montant
        res["lignes"].append({
            "Client": str(row.get("Client_Nom", "Inconnu")), "Appart": str(row.get("Appartement", "?")),
            "Dates": dates, "Nuits": nuits_txt, "Montant": montant,
        })
    return res


def depenses_mois(df_d: pd.DataFrame, mois: str) -> float:
    if df_d is None or df_d.empty or "Mois" not in df_d.columns or "Montant" not in df_d.columns:
        return 0.0
    return float(pd.to_numeric(df_d.loc[df_d["Mois"] == mois, "Montant"], errors="coerce").fillna(0).sum())


def lister_mois(df_s: pd.DataFrame, df_d: pd.DataFrame) -> list:
    """Tous les mois concernés par un séjour (prorata) ou une dépense, du plus récent au plus ancien."""
    mois_set = set()
    if df_d is not None and not df_d.empty and "Mois" in df_d.columns:
        mois_set.update(str(m) for m in df_d["Mois"].dropna().unique())
    if df_s is not None and not df_s.empty:
        for _, row in df_s.iterrows():
            if statut_effectif(row) in STATUTS_HORS_CA:
                continue
            d_ent, d_sor = parse_date(row.get("Date_Entree")), parse_date(row.get("Date_Sortie"))
            if d_ent and d_sor:
                curr = min(d_ent + timedelta(days=1), d_sor)
                while curr <= d_sor:
                    mois_set.add(curr.strftime("%m-%Y"))
                    curr += timedelta(days=1)
            elif pd.notna(row.get("Mois")):
                mois_set.add(str(row.get("Mois")))
    valides = []
    for m in mois_set:
        try:
            valides.append((datetime.strptime(m, "%m-%Y"), m))
        except Exception:
            continue
    return [m for _, m in sorted(valides, reverse=True)]


def charger_corrections_cumul() -> dict:
    df = charger("cumul_ca_corrections")
    res = {}
    if df is None or df.empty or "Mois" not in df.columns:
        return res
    for _, r in df.iterrows():
        m = str(r.get("Mois", "")).strip()
        if m:
            res[m] = {"cumul": num(r.get("Cumul")), "note": str(r.get("Note", "") or ""), "date": str(r.get("Date_Modif", "") or "")}
    return res


def enregistrer_correction_cumul(mois: str, valeur: float, note: str):
    ligne = {"Mois": mois, "Cumul": float(valeur), "Note": note, "Date_Modif": maintenant().strftime("%d/%m/%Y %H:%M")}
    remplacer_ligne("cumul_ca_corrections", ligne, action="Correction du cumul")
    st.cache_data.clear()


def supprimer_correction_cumul(mois: str):
    supprimer_ligne("cumul_ca_corrections", "Mois", mois)
    st.cache_data.clear()


def calculer_historique_cumul(df_s: pd.DataFrame, df_d: pd.DataFrame, mois_list: list) -> pd.DataFrame:
    """Cumul progressif du BÉNÉFICE NET (CA - commissions - dépenses) mois après mois.
    Une correction remplace le cumul du mois et sert de nouvelle base pour les mois suivants."""
    mois_valides = []
    for m in mois_list:
        try:
            mois_valides.append((datetime.strptime(m, "%m-%Y"), m))
        except Exception:
            continue
    mois_valides.sort()
    corrections = charger_corrections_cumul()
    cumul, lignes = 0.0, []
    for dt, m in mois_valides:
        d = details_mois(df_s, dt.month, dt.year)
        dep_m = depenses_mois(df_d, m)
        net_m = d["ca"] - d["comm"] - dep_m
        calcule = cumul + net_m
        corr = corrections.get(m)
        cumul = corr["cumul"] if corr else calcule
        lignes.append({
            "Mois": m, "CA du mois": d["ca"], "Commissions": d["comm"], "Dépenses": dep_m,
            "Net du mois": net_m, "Cumul calculé": calcule, "Cumul retenu": cumul,
            "Corrigé": "✏️ Oui" if corr else "", "Note": corr["note"] if corr else "",
        })
    return pd.DataFrame(lignes)


# =====================================================================
# MESSAGERIE & NOTIFICATIONS
# =====================================================================
def _lire_json(chemin: str) -> list:
    if not os.path.exists(chemin):
        return []
    try:
        with open(chemin, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _ecrire_json(chemin: str, donnees: list):
    tmp = chemin + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(donnees, f, ensure_ascii=False, indent=2)
    os.replace(tmp, chemin)  # écriture atomique : pas de fichier corrompu si deux personnes écrivent en même temps


def get_chat_messages() -> list:
    return _lire_json(CHAT_DB_PATH)


def save_chat_message(msg: dict):
    # Lecture + écriture sous verrou : deux messages envoyés en même temps ne s'écrasent plus
    with verrou_fichiers():
        msgs = get_chat_messages()
        msgs.append(msg)
        retires, msgs = msgs[:-500], msgs[-500:]  # on garde les 500 derniers messages
        _ecrire_json(CHAT_DB_PATH, msgs)
    for ancien in retires:  # supprime aussi les photos / vocaux des messages sortis de l'historique
        _supprimer_media(ancien)


def _supprimer_media(msg: dict):
    if msg.get("type") in ("image", "audio"):
        chemin = str(msg.get("content") or "")
        if chemin.startswith(CHAT_MEDIA_DIR) and os.path.exists(chemin):
            try:
                os.remove(chemin)
            except Exception:
                pass


def delete_chat_message(msg_id: str):
    with verrou_fichiers():
        msgs = get_chat_messages()
        cible = next((m for m in msgs if m.get("id") == msg_id), None)
        if not cible:
            return
        msgs.remove(cible)
        _ecrire_json(CHAT_DB_PATH, msgs)
    _supprimer_media(cible)


def nouveau_message(type_msg: str, contenu: str, sender: str = None) -> dict:
    return {
        "id": uuid.uuid4().hex,
        "timestamp": maintenant().strftime("%d/%m/%Y à %H:%M"),
        "sender": sender or st.session_state.role,
        "author": "Système" if sender == "System" else st.session_state.get("user_name", ""),
        "login": "" if sender == "System" else st.session_state.get("login", ""),
        "type": type_msg,
        "content": contenu,
    }


def notifier_nouvelle_occupation(appart: str, client: str, employe: str, de: str, ds: str, reservation: bool = False):
    emp_str = employe.strip() if employe and employe.strip() else "Employé(e)"
    if reservation:
        texte = (f"📅 **NOUVELLE RÉSERVATION** : **{appart}** est réservé par **{emp_str}** pour **{client}**, "
                 f"du {de} au {ds}. Il sera occupé à ces dates.")
    else:
        texte = (f"📢 **NOTIFICATION DE SÉJOUR** : l'appartement **{appart}** a été marqué **OCCUPÉ** par **{emp_str}** "
                 f"(Client : **{client}**, du {de} au {ds}).")
    save_chat_message(nouveau_message("text", texte, sender="System"))
    with verrou_fichiers():
        notifs = _lire_json(NOTIFICATION_OCCUPATION_FILE)
        notifs.insert(0, {
            "id": uuid.uuid4().hex, "appart": appart, "client": client, "employe": emp_str,
            "de": de, "ds": ds, "type": "reservation" if reservation else "occupation", "timestamp": maintenant().strftime("%d/%m/%Y %H:%M"),
        })
        _ecrire_json(NOTIFICATION_OCCUPATION_FILE, notifs[:10])


# =====================================================================
# ÉTAT DES APPARTEMENTS (occupation, maintenance, alertes 11h00)
# =====================================================================
def obtenir_etats() -> tuple:
    """Retourne (bloques, occupes, a_venir).
    - occupes : séjours « En cours » (client arrivé)
    - a_venir : réservations (Réservé / Confirmé), y compris celles dont le client est attendu aujourd'hui"""
    df_s = charger("sejours")
    df_m = charger("maintenance")
    now = maintenant()
    bloques, occupes, a_venir = {}, {}, []

    if not df_m.empty and "Statut" in df_m.columns:
        for _, row in df_m.iterrows():
            if str(row.get("Statut", "")).strip().lower() == "inaccessible":
                bloques[str(row.get("Appartement"))] = str(row.get("Raison", "") or "Maintenance technique")

    if not df_s.empty and "Statut" in df_s.columns:
        for _, row in df_s.iterrows():
            statut = statut_effectif(row)
            if statut not in STATUTS_ACTIFS:
                continue
            d_sor, d_ent = parse_date(row.get("Date_Sortie")), parse_date(row.get("Date_Entree"))
            if not d_sor:
                continue
            app = str(row.get("Appartement"))
            if statut in STATUTS_RESA:
                debut = d_ent or now.date()
                a_venir.append({
                    "id_sej": str(row.get("id", "")), "appart": app, "client": str(row.get("Client_Nom", "")),
                    "tel": str(row.get("Tel_Client", "")), "debut": debut, "fin": d_sor, "statut": statut,
                    "paiement": str(row.get("Paiement", "Non Payé")), "employe": str(row.get("Employe_Nom", "")),
                    "montant": num(row.get("Montant_Total")),
                    # La veille de l'arrivée (et ensuite), on demande si la réservation tient toujours
                    "a_confirmer": statut == "Réservé" and now.date() >= debut - timedelta(days=1),
                    "arrivee_due": debut <= now.date(),
                    "en_retard": debut < now.date(),
                })
                continue
            # Deux séjours « En cours » sur le même appartement (check-out oublié) :
            # on affiche celui qui se termine le plus tôt, pour que le retard soit visible.
            if app in occupes and occupes[app]["_d_sor"] <= d_sor:
                continue
            h_lib = CONFIG["TZ_BF"].localize(datetime.combine(d_sor, time(11, 0)))
            retard = now >= h_lib
            occupes[app] = {
                "debut": d_ent.strftime("%d/%m/%Y") if d_ent else str(row.get("Date_Entree", "")),
                "fin": h_lib.strftime("%d/%m/%Y à 11h00"),
                "nuits": max(1, (d_sor - d_ent).days) if d_ent else None,
                "paiement": str(row.get("Paiement", "Non Payé")),
                "mode_paiement": str(row.get("Mode_Paiement", "") or "Espèces"),
                "id_sej": str(row.get("id", "")),
                "client": str(row.get("Client_Nom", "")),
                "montant": num(row.get("Montant_Total")),
                "tel": str(row.get("Tel_Client", "")),
                "employe_nom": str(row.get("Employe_Nom", "")),
                "retard": retard,
                "depart_aujourdhui": now.date() == d_sor and not retard,
                "_d_ent": d_ent, "_d_sor": d_sor,
            }
    a_venir.sort(key=lambda r: r["debut"])
    return bloques, occupes, a_venir


def calculer_alertes(occupes: dict) -> list:
    """Séjours à libérer (à partir de 10h55 le jour du départ, ou en retard) qui concernent l'utilisateur."""
    now = maintenant()
    user_curr = st.session_state.get("user_name", "").strip().lower()
    est_adm = st.session_state.get("role") == "admin"
    alertes = []
    for app_name, info in occupes.items():
        bientot = info["retard"] or (info["depart_aujourdhui"] and now.time() >= time(10, 55))
        emp = info["employe_nom"].strip().lower()
        concerne = est_adm or not emp or emp == user_curr or (user_curr and (user_curr in emp or emp in user_curr))
        if bientot and concerne:
            alertes.append((app_name, info))
    return alertes


def conflit_reservation(app: str, d_ent: date, d_sor: date, exclure_id: str = None):
    """Retourne le séjour en cours ou la réservation qui chevauche [d_ent, d_sor[ dans cet appartement, ou None."""
    df_s = charger("sejours")
    if df_s.empty or not {"Appartement", "Statut"}.issubset(df_s.columns):
        return None
    for _, r in df_s[df_s["Appartement"] == app].iterrows():
        if statut_effectif(r) not in STATUTS_ACTIFS:
            continue
        if exclure_id and str(r.get("id")) == str(exclure_id):
            continue
        e, s = parse_date(r.get("Date_Entree")), parse_date(r.get("Date_Sortie"))
        if e and s and d_ent < s and d_sor > e:
            return r
    return None


# =====================================================================
# GÉNÉRATION PDF (compatible fpdf 1.7 et fpdf2)
# =====================================================================
_REMPLACEMENTS_PDF = str.maketrans({
    "’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...",
    "œ": "oe", "Œ": "OE", " ": " ", " ": " ", "€": "EUR",
})


def clean_txt(text) -> str:
    """Les polices de base du PDF ne connaissent que le latin-1 : on remplace d'abord les caractères
    courants (apostrophe typographique de WhatsApp, tirets, « œ »…) au lieu de les transformer en « ? »."""
    return str(text).translate(_REMPLACEMENTS_PDF).encode("latin-1", "replace").decode("latin-1")


def pdf_vers_bytes(pdf: FPDF) -> bytes:
    sortie = pdf.output(dest="S")
    if isinstance(sortie, str):  # fpdf 1.7
        return sortie.encode("latin-1", "replace")
    return bytes(sortie)  # fpdf2 renvoie un bytearray


def _logo_pdf(pdf: FPDF, x: float, y: float, w: float) -> float:
    """Place le logo dans un PDF et renvoie sa hauteur en mm (0 si le fichier est absent)."""
    if not LOGO_PDF:
        return 0
    try:
        pdf.image(LOGO_PDF, x=x, y=y, w=w)
        return w * 680 / 2039  # proportions du logo horizontal
    except Exception:
        return 0


def _entete_residence(pdf: FPDF, titre: str):
    h_logo = _logo_pdf(pdf, x=(210 - 70) / 2, y=10, w=70)
    if h_logo:
        pdf.set_y(10 + h_logo + 2)
    else:
        pdf.set_font("Arial", "B", 20)
        pdf.set_text_color(142, 59, 31)
        pdf.cell(0, 12, clean_txt("RÉSIDENCE PARADISO"), ln=True, align="C")
    pdf.set_font("Arial", "", 11)
    pdf.set_text_color(127, 140, 141)
    pdf.cell(0, 6, clean_txt(f"Téléphone de la résidence : {CONFIG['TEL_RESIDENCE']}"), ln=True, align="C")
    pdf.ln(5)
    pdf.set_draw_color(142, 59, 31)
    pdf.set_line_width(0.6)
    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.set_line_width(0.2)
    pdf.ln(10)
    pdf.set_font("Arial", "B", 14)
    pdf.set_text_color(142, 59, 31)
    pdf.cell(0, 10, clean_txt(titre), ln=True, align="C")
    pdf.set_text_color(0, 0, 0)
    pdf.ln(8)


def _signature(pdf: FPDF, x: float, y: float):
    for fichier in ("signature.png", "signature.jpg"):
        if os.path.exists(fichier):
            pdf.image(fichier, x=x, y=y, w=40)
            break


def imprimer_bilan(mois_code: str, ca: float, ca_paye: float, ca_attente: float, comm: float, dep: float, net: float,
                   df_dep: pd.DataFrame, df_s_mois: pd.DataFrame, cumul_ca: float = None, cumul_corrige: bool = False) -> bytes:
    m_num, annee = mois_code.split("-")
    pdf = FPDF()
    pdf.add_page()
    _entete_residence(pdf, f"BILAN MENSUEL - {MOIS_FR.get(m_num, 'INCONNU')} {annee}")

    pdf.set_fill_color(236, 240, 241)
    pdf.set_draw_color(189, 195, 199)
    w1, w2 = 95, 95

    def ligne(libelle, valeur, style_lib="B", taille=11, bord=1, fill=True, h=10):
        pdf.set_font("Arial", style_lib, taille)
        pdf.cell(w1, h, clean_txt(libelle), border=bord, align="L", fill=fill)
        pdf.set_font("Arial", "" if style_lib == "B" else style_lib, taille)
        pdf.cell(w2, h, clean_txt(fmt_f(valeur)), border=bord, align="R", ln=True)

    ligne("CHIFFRE D'AFFAIRES (CA) GLOBAL", ca)
    ligne("   Dont CA Encaissé (Payé)", ca_paye, "I", 10, "LR", False, 8)
    ligne("   Dont CA En Attente (Non Payé)", ca_attente, "I", 10, "LRB", False, 8)
    ligne("TOTAL COMMISSIONS", comm)
    ligne("TOTAL DÉPENSES", dep)
    pdf.set_text_color(39, 174, 96)
    ligne("BÉNÉFICE NET RESTANT", net, taille=12)
    if cumul_ca is not None:
        pdf.set_text_color(41, 128, 185)
        ligne("CUMUL BÉNÉFICE NET À FIN DE MOIS" + (" (corrigé)" if cumul_corrige else ""), cumul_ca)
    pdf.set_text_color(0, 0, 0)
    pdf.ln(10)

    pdf.set_font("Arial", "B", 12)
    pdf.cell(0, 10, clean_txt("DÉTAIL DES REVENUS DU MOIS (PRORATA) :"), ln=True)
    if df_s_mois is not None and not df_s_mois.empty:
        ws = [45, 25, 65, 20, 35]
        pdf.set_font("Arial", "B", 9)
        for i, h in enumerate(["Client", "Appart.", "Période globale", "Nuits", "Montant (Mois)"]):
            pdf.cell(ws[i], 8, clean_txt(h), border=1, align="C", fill=True, ln=(i == 4))
        pdf.set_font("Arial", "", 9)
        for _, r in df_s_mois.iterrows():
            pdf.cell(ws[0], 8, clean_txt(str(r.get("Client", ""))[:25]), border=1)
            pdf.cell(ws[1], 8, clean_txt(r.get("Appart", "")), border=1, align="C")
            pdf.cell(ws[2], 8, clean_txt(r.get("Dates", "")), border=1, align="C")
            pdf.cell(ws[3], 8, clean_txt(r.get("Nuits", "")), border=1, align="C")
            pdf.cell(ws[4], 8, clean_txt(fmt_f(r.get("Montant", 0), " F")), border=1, align="R", ln=True)
    else:
        pdf.set_font("Arial", "I", 10)
        pdf.cell(0, 10, clean_txt("Aucun revenu enregistré sur ce mois."), ln=True)
    pdf.ln(5)

    pdf.set_font("Arial", "B", 12)
    pdf.cell(0, 10, clean_txt("DÉTAIL DES DÉPENSES :"), ln=True)
    if df_dep is not None and not df_dep.empty:
        wd = [25, 95, 30, 40]
        pdf.set_font("Arial", "B", 10)
        for i, h in enumerate(["Date", "Motif", "Appart.", "Montant"]):
            pdf.cell(wd[i], 8, clean_txt(h), border=1, align="C", fill=True, ln=(i == 3))
        pdf.set_font("Arial", "", 10)
        for _, r in df_dep.iterrows():
            pdf.cell(wd[0], 8, clean_txt(r.get("Date", "")), border=1, align="C")
            pdf.cell(wd[1], 8, clean_txt(str(r.get("Motif", ""))[:50]), border=1)
            pdf.cell(wd[2], 8, clean_txt(r.get("Appartement", "")), border=1, align="C")
            pdf.cell(wd[3], 8, clean_txt(fmt_f(r.get("Montant", 0), " F")), border=1, align="R", ln=True)
    else:
        pdf.set_font("Arial", "I", 11)
        pdf.cell(0, 10, clean_txt("Aucune dépense enregistrée sur ce mois."), ln=True)

    pdf.ln(15)
    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.ln(5)
    pdf.set_font("Arial", "I", 10)
    pdf.set_text_color(127, 140, 141)
    pdf.cell(0, 10, clean_txt("Document généré automatiquement par le système Résidence PARADISO."), ln=True, align="C")
    return pdf_vers_bytes(pdf)


def generer_recu_pdf(info: dict, appart: str) -> bytes:
    pdf = FPDF()
    pdf.add_page()
    _entete_residence(pdf, "REÇU DE SÉJOUR")

    mode_p = info.get("mode_paiement") or "Espèces"
    pdf.set_font("Arial", "", 11)
    for lib, cle in (("Client", "client"), ("Téléphone", "tel"), ("Début du séjour", "debut"), ("Fin du séjour", "fin")):
        pdf.cell(0, 6, clean_txt(f"{lib} : {info.get(cle, '')}"), ln=True)
    pdf.cell(0, 6, clean_txt(f"Mode de règlement : {mode_p}"), ln=True)
    pdf.ln(8)

    montant = int(num(info.get("montant")))
    tarif = prix_nuitee(appart)
    nuits = info.get("nuits") or (int(montant // tarif) if tarif else 0)
    prix_unitaire = montant / nuits if nuits else tarif

    pdf.set_font("Arial", "B", 11)
    pdf.set_fill_color(236, 240, 241)
    pdf.set_draw_color(189, 195, 199)
    w = [80, 35, 25, 50]
    for i, h in enumerate(["Désignation", "Prix Unitaire", "Nuits", "Total"]):
        pdf.cell(w[i], 8, clean_txt(h), border=1, align="C", fill=True, ln=(i == 3))
    pdf.set_font("Arial", "", 11)
    pdf.cell(w[0], 10, clean_txt(f"Séjour - {appart}"), border=1)
    pdf.cell(w[1], 10, clean_txt(fmt_f(prix_unitaire, " F")), border=1, align="R")
    pdf.cell(w[2], 10, clean_txt(nuits), border=1, align="C")
    pdf.cell(w[3], 10, clean_txt(fmt_f(montant)), border=1, align="R", ln=True)
    pdf.ln(8)

    paye = est_paye(info.get("paiement"))
    pdf.set_text_color(*((39, 174, 96) if paye else (192, 57, 43)))
    pdf.set_font("Arial", "B", 12)
    pdf.cell(190, 8, clean_txt(f"STATUT PAIEMENT : {'RÉGLÉ (' + mode_p.upper() + ')' if paye else 'NON RÉGLÉ'}"), align="R", ln=True)
    pdf.set_text_color(0, 0, 0)

    pdf.ln(15)
    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.ln(5)
    pdf.set_font("Arial", "I", 10)
    pdf.set_text_color(127, 140, 141)
    pdf.cell(0, 10, clean_txt("Merci de votre confiance. Contactez-nous pour toute assistance."), ln=True, align="C")
    pdf.ln(5)
    y_sig = pdf.get_y()
    pdf.cell(0, 5, clean_txt("La Direction PARADISO."), ln=True, align="R")
    _signature(pdf, 150, y_sig + 5)
    return pdf_vers_bytes(pdf)


def generer_fiche_police_pdf(info: dict) -> bytes:
    pdf = FPDF()
    pdf.add_page()
    avec_logo = bool(_logo_pdf(pdf, x=158, y=7, w=42))
    pdf.set_y(10)
    pdf.set_font("Arial", "B", 10)
    pdf.cell(100, 5, clean_txt("RÉPUBLIQUE DU BURKINA FASO"))
    pdf.cell(90, 5, "" if avec_logo else clean_txt("RÉSIDENCE PARADISO"), align="R", ln=True)
    pdf.set_font("Arial", "I", 9)
    pdf.cell(100, 5, clean_txt("Unité - Progrès - Justice"))
    pdf.cell(90, 5, "" if avec_logo else clean_txt("Ouagadougou, Burkina Faso"), align="R", ln=True)
    pdf.cell(100, 5, clean_txt("MINISTÈRE DE LA SÉCURITÉ INTÉRIEURE"))
    pdf.cell(90, 5, clean_txt("Ouagadougou, Burkina Faso") if avec_logo else clean_txt(f"Tél : {CONFIG['TEL_RESIDENCE']}"),
             align="R", ln=True)
    pdf.cell(100, 5, clean_txt("DIRECTION DE LA POLICE NATIONALE"))
    pdf.cell(90, 5, clean_txt(f"Tél : {CONFIG['TEL_RESIDENCE']}") if avec_logo else "", align="R", ln=True)
    pdf.ln(5)
    pdf.set_draw_color(44, 62, 80)
    pdf.set_line_width(0.8)
    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.ln(8)

    pdf.set_font("Arial", "B", 14)
    pdf.set_text_color(44, 62, 80)
    pdf.cell(0, 10, clean_txt("FICHE INDIVIDUELLE DE POLICE - DÉCLARATION D'HÉBERGEMENT"), ln=True, align="C")
    pdf.set_font("Arial", "I", 9)
    pdf.set_text_color(100, 100, 100)
    pdf.cell(0, 5, clean_txt("(Immatriculation des clients de passage dans les établissements d'hébergement)"), ln=True, align="C")
    pdf.ln(8)

    pdf.set_draw_color(189, 195, 199)
    pdf.set_line_width(0.2)
    pdf.set_fill_color(236, 240, 241)
    pdf.set_text_color(0, 0, 0)
    champs = [
        ("Nom & Prénom(s) du Client", "Client_Nom"), ("Date de Naissance", "Date_Naissance"),
        ("Provenance / Nationalité", "Provenance"), ("Type de Pièce d'Identité", "Piece_Type"),
        ("Numéro de la Pièce d'Identité", "Piece_Num"), ("Numéro Téléphone Client", "Tel_Client"),
        ("Date d'Arrivée (Entrée)", "Date_Entree"), ("Date de Départ (Sortie)", "Date_Sortie"),
        ("Appartement Attribué", "Appartement"), ("Motif / Raison du Séjour", "Raison"),
        ("Employé ayant enregistré", "Employe_Nom"),
    ]
    for label, cle in champs:
        val = info.get(cle, "") or ("Séjour touristique / professionnel" if cle == "Raison" else "")
        pdf.set_font("Arial", "B", 10)
        pdf.cell(70, 8, clean_txt(f" {label}"), border=1, fill=True)
        pdf.set_font("Arial", "", 10)
        pdf.cell(120, 8, clean_txt(f" {str(val)[:70]}"), border=1, ln=True)

    pdf.ln(12)
    pdf.set_font("Arial", "I", 9)
    pdf.cell(0, 5, clean_txt(f"Fiche établie à Ouagadougou le {maintenant():%d/%m/%Y à %H:%M}"), ln=True)
    pdf.ln(10)
    y_sig = pdf.get_y()
    pdf.set_font("Arial", "B", 10)
    pdf.cell(90, 5, clean_txt("Signature du Client :"))
    pdf.cell(90, 5, clean_txt("Cachet & Visa de la Résidence :"), align="R", ln=True)
    _signature(pdf, 145, y_sig + 8)
    return pdf_vers_bytes(pdf)


def generer_registre_police_pdf(df_sejours: pd.DataFrame, periode_label: str) -> bytes:
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()
    _logo_pdf(pdf, x=10, y=7, w=36)
    pdf.set_y(10)
    pdf.set_font("Arial", "B", 11)
    pdf.cell(0, 6, clean_txt("RÉPUBLIQUE DU BURKINA FASO - MINISTÈRE DE LA SÉCURITÉ INTÉRIEURE"), ln=True, align="C")
    pdf.set_font("Arial", "B", 14)
    pdf.cell(0, 8, clean_txt(f"REGISTRE OFFICIEL DE POLICE DES CLIENTS DE PASSAGE ({periode_label.upper()})"), ln=True, align="C")
    pdf.set_font("Arial", "I", 10)
    pdf.cell(0, 6, clean_txt(f"Établissement : RÉSIDENCE PARADISO (Ouagadougou, Tél : {CONFIG['TEL_RESIDENCE']})"), ln=True, align="C")
    pdf.ln(5)

    cols_w = [45, 25, 30, 25, 35, 30, 25, 25, 37]
    colonnes = [("Nom & Prénom Client", "Client_Nom", 25), ("Date Naiss.", "Date_Naissance", 12),
                ("Provenance", "Provenance", 18), ("Pièce", "Piece_Type", 12), ("N° Pièce", "Piece_Num", 20),
                ("Téléphone", "Tel_Client", 16), ("Arrivée", "Date_Entree", 12), ("Départ", "Date_Sortie", 12),
                ("Logement", "Appartement", 20)]

    def entete_tableau():
        pdf.set_font("Arial", "B", 9)
        pdf.set_fill_color(220, 230, 242)
        for i, (h, _, _) in enumerate(colonnes):
            pdf.cell(cols_w[i], 8, clean_txt(h), border=1, align="C", fill=True)
        pdf.ln()
        pdf.set_font("Arial", "", 8)

    entete_tableau()
    if df_sejours is not None and not df_sejours.empty:
        for _, r in df_sejours.iterrows():
            if pdf.get_y() > 185:  # nouvelle page avec l'en-tête du tableau
                pdf.add_page()
                entete_tableau()
            for i, (_, cle, maxlen) in enumerate(colonnes):
                pdf.cell(cols_w[i], 7, clean_txt(str(r.get(cle, "") or "")[:maxlen]), border=1,
                         align="L" if i in (0, 2, 4) else "C", ln=(i == len(colonnes) - 1))
    else:
        pdf.cell(sum(cols_w), 10, clean_txt("Aucun client enregistré sur cette période."), border=1, align="C", ln=True)

    pdf.ln(8)
    pdf.set_font("Arial", "I", 8)
    pdf.cell(0, 5, clean_txt(f"Registre certifié conforme et transmis aux autorités de police le {maintenant():%d/%m/%Y à %H:%M}."), align="R")
    return pdf_vers_bytes(pdf)


# =====================================================================
# FORMULAIRES RÉUTILISÉS (enregistrement & modification d'un séjour)
# =====================================================================
def formulaire_enregistrement(cle: str, appartements: list, index_appart: int = 0, avec_scan: bool = False,
                              reservation: bool = False):
    """Formulaire de nouveau client ou de réservation (reservation=True : arrivée à une date future).
    Une seule version, utilisée par le tableau de bord et la page d'enregistrement."""
    # Le formulaire n'est vidé qu'après un enregistrement réussi (avant, une simple erreur de saisie effaçait tout).
    gen = st.session_state.setdefault(f"gen_form_{cle}", 0)
    with st.form(f"form_enreg_{cle}_{gen}"):
        st.markdown("###### 👤 Client")
        c1, c2, c3 = st.columns(3)
        with c1:
            nom = st.text_input("Nom & prénom du client *", placeholder="Ex : Jean Dupont")
            dnais = st.date_input("Date de naissance", value=date(1990, 1, 1), min_value=date(1920, 1, 1), max_value=aujourdhui())
            prov = st.text_input("Provenance (Pays / Ville)")
        with c2:
            ci, ct = st.columns([1, 2])
            indicatif = ci.text_input("Indicatif", value="+226")
            tel = ct.text_input("Téléphone *", placeholder="70 00 00 00")
            piece = st.selectbox("Type de pièce", PIECES)
            pnum = st.text_input("N° de pièce *")
        with c3:
            if reservation:
                demain = aujourdhui() + timedelta(days=1)
                dent = st.date_input("Date d'arrivée prévue *", value=demain, min_value=demain, format="DD/MM/YYYY")
            else:
                dent = st.date_input("Date d'entrée", value=aujourdhui(), format="DD/MM/YYYY")
            nuits = st.number_input("Nombre de nuits *", min_value=1, step=1)
            if len(appartements) > 1:
                app = st.selectbox("Appartement attribué", appartements, index=index_appart)
            else:
                app = appartements[0]
                st.text_input("Appartement attribué", value=app, disabled=True)
            params = parametres()
            st.caption("Tarif / nuit : " + " · ".join(f"{a} : {fmt_f(prix_nuitee(a, params), ' F')}" for a in appartements))

        st.markdown("###### 💳 Paiement & suivi")
        c4, c5, c6 = st.columns(3)
        with c4:
            statut_paiement = st.selectbox("Statut du paiement", ["Non Payé", "Payé"])
            mode_paiement = st.selectbox("Mode de règlement", MODES_PAIEMENT)
        with c5:
            # L'employé est celui qui est connecté (traçabilité) : plus de saisie libre du nom
            st.text_input("Employé responsable", value=st.session_state.get("user_name", ""), disabled=True)
            enom = st.session_state.get("user_name", "")
            etel = st.text_input("Téléphone de l'employé")
        with c6:
            dnom = st.text_input("Démarcheur (optionnel)", help=f"Commission de {taux_commission(params) * 100:g} % si renseigné")
            dtel = st.text_input("Téléphone du démarcheur")
        rais_s = st.text_area("Raison du séjour", height=70)

        scan_img = None
        if avec_scan:
            st.markdown("###### 📸 Pièce d'identité (photo ou scan)")
            s1, s2 = st.columns(2)
            scan_cam = s1.camera_input("Prendre la pièce en photo")
            scan_file = s2.file_uploader("Ou importer une photo (JPG, PNG)", type=["png", "jpg", "jpeg"], key=f"scan_{cle}_{gen}")
            scan_img = scan_cam or scan_file

        valider = st.form_submit_button("ENREGISTRER LA RÉSERVATION 📅" if reservation else "VALIDER L'ENREGISTREMENT ✅",
                                        use_container_width=True, type="primary")

    if not valider:
        return
    if not nom.strip() or not tel.strip() or not pnum.strip():
        st.warning("Veuillez remplir les champs obligatoires (*).")
        return

    if app in obtenir_etats()[0]:
        st.error(f"⛔ {app} est en maintenance : impossible d'y enregistrer un client.")
        return

    # Vérifie qu'aucun séjour en cours ne chevauche ces dates dans cet appartement
    dsor = dent + timedelta(days=int(nuits))
    conflit = conflit_reservation(app, dent, dsor)
    if conflit is not None:
        e, s = parse_date(conflit.get("Date_Entree")), parse_date(conflit.get("Date_Sortie"))
        st.error(f"⛔ {app} est déjà pris par {conflit.get('Client_Nom', '')} du {e:%d/%m/%Y} au {s:%d/%m/%Y} "
                 f"({statut_effectif(conflit).lower()}). Choisissez d'autres dates ou un autre appartement.")
        return
    statut_initial = "Réservé" if dent > aujourdhui() else "En cours"

    params = parametres()
    total = round(int(nuits) * prix_nuitee(app, params))
    comm = round(total * taux_commission(params)) if dnom.strip() else 0
    nouvel_id = f"VIP-{uuid.uuid4().hex[:6].upper()}"

    piece_path = ""
    if scan_img is not None:
        ext = ".png" if str(getattr(scan_img, "type", "")).endswith("png") else ".jpg"
        piece_path = os.path.join(ID_SCANS_DIR, f"{nouvel_id}_scan{ext}")
        try:
            with open(piece_path, "wb") as f_out:
                f_out.write(scan_img.getbuffer())
        except Exception:
            piece_path = ""

    data = {
        "id": nouvel_id, "Client_Nom": nom.strip(), "Date_Naissance": str(dnais), "Provenance": prov,
        "Piece_Type": piece, "Piece_Num": pnum.strip(), "Tel_Client": normaliser_tel(indicatif, tel),
        "Date_Entree": str(dent), "Date_Sortie": str(dsor), "Raison": rais_s, "Appartement": app,
        "Employe_Nom": enom, "Employe_Tel": etel,
        "Demarcheur_Nom": dnom.strip() or "Aucun", "Demarcheur_Tel": dtel.strip() or "Aucun",
        "Montant_Total": total, "Commission": comm, "Mois": dent.strftime("%m-%Y"), "Statut": statut_initial,
        "Paiement": statut_paiement, "Mode_Paiement": mode_paiement, "Piece_Scan_Path": piece_path,
    }
    if sauver(data, "sejours"):
        est_resa = statut_initial == "Réservé"
        notifier_nouvelle_occupation(app, nom.strip(), enom, f"{dent:%d/%m/%Y}", f"{dsor:%d/%m/%Y}", reservation=est_resa)
        st.session_state.appart_cible = None
        st.session_state[f"gen_form_{cle}"] = gen + 1  # nouveau formulaire vide
        if est_resa:
            pause_et_relancer(message=f"📅 Réservation enregistrée : {nom.strip()} – {app} – du {dent:%d/%m/%Y} au {dsor:%d/%m/%Y}")
        else:
            pause_et_relancer(message=f"✅ Séjour enregistré : {nom.strip()} – {app} – {fmt_f(total)}")


def formulaire_edition_sejour(row: pd.Series, cle: str, appart_fixe: str = None, avec_statut: bool = True) -> bool:
    """Formulaire de modification d'un séjour (une seule version pour tout le programme)."""
    id_sej = str(row.get("id", ""))
    d_entree_val = parse_date(row.get("Date_Entree"), aujourdhui())
    d_sortie_val = parse_date(row.get("Date_Sortie"), aujourdhui())
    d_nais_val = parse_date(row.get("Date_Naissance"), date(1990, 1, 1))
    nuits_val = max(1, (d_sortie_val - d_entree_val).days)

    with st.form(f"edit_{cle}_{id_sej}"):
        c1, c2, c3 = st.columns(3)
        with c1:
            e_nom = st.text_input("Nom client", value=str(row.get("Client_Nom", "")))
            e_dnais = st.date_input("Date de naissance", value=d_nais_val, min_value=date(1920, 1, 1))
            e_tel = st.text_input("Téléphone complet", value=str(row.get("Tel_Client", "")))
            e_prov = st.text_input("Provenance", value=str(row.get("Provenance", "")))
        with c2:
            p_act = str(row.get("Piece_Type", "CNI"))
            e_piece = st.selectbox("Type de pièce", PIECES, index=PIECES.index(p_act) if p_act in PIECES else 0)
            e_pnum = st.text_input("N° de pièce", value=str(row.get("Piece_Num", "")))
            e_dent = st.date_input("Date d'entrée", value=d_entree_val)
            e_nuits = st.number_input("Nombre de nuits", min_value=1, step=1, value=nuits_val)
        with c3:
            if appart_fixe:
                e_app = appart_fixe
                st.text_input("Appartement", value=appart_fixe, disabled=True)
            else:
                apps = CONFIG["APPARTEMENTS"]
                cur = str(row.get("Appartement", apps[0]))
                e_app = st.selectbox("Appartement", apps, index=apps.index(cur) if cur in apps else 0)
            e_montant = st.number_input("Montant total (F CFA)", min_value=0, step=1000,
                                        value=int(num(row.get("Montant_Total"), nuits_val * prix_nuitee(str(row.get("Appartement", ""))))),
                                        help="Si vous changez le nombre de nuits sans toucher au montant, il est recalculé automatiquement.")
            e_paiement = st.selectbox("Statut du paiement", ["Non Payé", "Payé"], index=1 if est_paye(row.get("Paiement")) else 0)
            m_act = str(row.get("Mode_Paiement", "Espèces"))
            e_mode_p = st.selectbox("Mode de règlement", MODES_PAIEMENT, index=MODES_PAIEMENT.index(m_act) if m_act in MODES_PAIEMENT else 0)
            e_statut = None
            if avec_statut:
                s_act = statut_effectif(row)
                e_statut = st.selectbox("Statut du séjour", STATUTS_SEJOUR,
                                        index=STATUTS_SEJOUR.index(s_act) if s_act in STATUTS_SEJOUR else 0,
                                        help="Réservé / Confirmé : client pas encore arrivé (ne compte pas dans les bénéfices).")
        st.write("---")
        a1, a2 = st.columns(2)
        with a1:
            e_enom = st.text_input("Employé de garde", value=str(row.get("Employe_Nom", "")))
            e_rais = st.text_area("Raison du séjour", value=str(row.get("Raison", "")))
        with a2:
            e_dnom = st.text_input("Nom du démarcheur", value=str(row.get("Demarcheur_Nom", "")))
            e_comm = st.number_input("Commission (F CFA)", min_value=0, value=int(num(row.get("Commission"))))
        b1, b2 = st.columns(2)
        sauvegarder = b1.form_submit_button("SAUVEGARDER LES MODIFICATIONS 💾", use_container_width=True, type="primary")
        annuler = b2.form_submit_button("Annuler", use_container_width=True)

    if annuler:
        return True
    if sauvegarder:
        dsor = e_dent + timedelta(days=int(e_nuits))
        montant_initial = int(num(row.get("Montant_Total"), nuits_val * prix_nuitee(str(row.get("Appartement", "")))))
        comm_initiale = int(num(row.get("Commission")))
        # Prolongation : si le nombre de nuits change mais que le montant n'a pas été touché,
        # on recalcule montant et commission au même prix par nuit (oubli fréquent).
        if int(e_nuits) != nuits_val and int(e_montant) == montant_initial:
            prix_nuit = montant_initial / nuits_val if montant_initial else prix_nuitee(e_app)
            e_montant = round(prix_nuit * int(e_nuits))
            if int(e_comm) == comm_initiale and comm_initiale:
                e_comm = round(comm_initiale / nuits_val * int(e_nuits))
            st.info(f"💡 Montant recalculé pour {int(e_nuits)} nuit(s) : {fmt_f(e_montant)}")
        statut_final = e_statut or str(row.get("Statut", ""))
        if statut_final in STATUTS_ACTIFS:
            conflit = conflit_reservation(e_app, e_dent, dsor, exclure_id=id_sej)
            if conflit is not None:
                st.error(f"⛔ Conflit : {e_app} est déjà pris par {conflit.get('Client_Nom', '')} "
                         f"du {conflit.get('Date_Entree', '')} au {conflit.get('Date_Sortie', '')}.")
                return False
        maj = {
            "Client_Nom": e_nom, "Date_Naissance": str(e_dnais), "Provenance": e_prov, "Piece_Type": e_piece,
            "Piece_Num": e_pnum, "Tel_Client": e_tel, "Date_Entree": str(e_dent), "Date_Sortie": str(dsor),
            "Raison": e_rais, "Appartement": e_app, "Employe_Nom": e_enom, "Demarcheur_Nom": e_dnom,
            "Montant_Total": e_montant, "Commission": e_comm, "Paiement": e_paiement, "Mode_Paiement": e_mode_p,
            "Mois": e_dent.strftime("%m-%Y"),
        }
        if e_statut:
            maj["Statut"] = e_statut
        if patch_sejour(id_sej, maj):
            st.success("✅ Modifications enregistrées !")
            return True
    return False


# =====================================================================
# STYLE (CSS)
# =====================================================================
st.markdown("""
<style>
    [data-testid="stGitHubIcon"], .viewerBadge_container__1QSob, .styles_viewerBadge__1yB5_,
    .viewerBadge_link__1S137, .viewerBadge_text__1JaDK, a[href^="https://github.com/"] {
        display: none !important; visibility: hidden !important;
    }
    div.card {
        padding: 18px 14px; border-radius: 16px; color: white; text-align: center; margin-bottom: 10px;
        box-shadow: 0 8px 16px rgba(0,0,0,0.15); transition: transform .2s ease, box-shadow .2s ease;
        border: 1px solid rgba(255,255,255,0.1); min-height: 150px;
    }
    div.card:hover { transform: translateY(-4px); box-shadow: 0 12px 20px rgba(0,0,0,0.2); }
    div.card-maintenance { background: linear-gradient(135deg, #e74c3c 0%, #c0392b 100%); }
    div.card-occupe { background: linear-gradient(135deg, #e67e22 0%, #d35400 100%); }
    div.card-depart-today { background: linear-gradient(135deg, #f39c12 0%, #f1c40f 100%); }
    div.card-depart-today, div.card-depart-today h3, div.card-depart-today p, div.card-depart-today small { color: #111 !important; }
    div.card-retard { background: linear-gradient(135deg, #c0392b 0%, #8e44ad 100%); animation: pulseAlert 2s infinite; }
    @keyframes pulseAlert {
        0% { box-shadow: 0 0 0 0 rgba(231,76,60,.7); } 70% { box-shadow: 0 0 0 12px rgba(231,76,60,0); }
        100% { box-shadow: 0 0 0 0 rgba(231,76,60,0); }
    }
    div.card-libre { background: linear-gradient(135deg, #2ecc71 0%, #27ae60 100%); }
    div.card-reserve { background: linear-gradient(135deg, #3498db 0%, #1f4e9c 100%); }
    div.card span.resa { display: inline-block; margin-top: 8px; padding: 3px 8px; border-radius: 6px;
                         background: rgba(0,0,0,.22); font-size: 12px; font-weight: 600; }
    .legende span { display: inline-block; margin: 2px 10px 2px 0; font-size: 13px; }
    .legende i { display: inline-block; width: 12px; height: 12px; border-radius: 3px; margin-right: 4px; vertical-align: -1px; }
    .planning { overflow-x: auto; }
    .planning table { border-collapse: collapse; width: 100%; font-size: 12px; }
    .planning th, .planning td { border: 1px solid rgba(127,127,127,.25); padding: 4px 2px; text-align: center; min-width: 46px; }
    .planning th { background: rgba(127,140,141,.12); font-weight: 600; }
    .planning td.app { font-weight: 700; text-align: left; padding-left: 6px; min-width: 80px; }
    .planning td.oc { background: #e67e22; color: #fff; }
    .planning td.re { background: #5dade2; color: #fff; }
    .planning td.co { background: #1f4e9c; color: #fff; }
    .planning td.mt { background: #95a5a6; color: #fff; }
    .planning td.li { background: rgba(46,204,113,.12); color: #27ae60; }
    .planning th.auj { background: #f1c40f; color: #111; }
    div.card h3 { margin: 0 0 8px 0; font-size: 21px; font-weight: 700; text-shadow: 1px 1px 2px rgba(0,0,0,.2); }
    div.card p { margin: 0; font-size: 15px; font-weight: 600; text-transform: uppercase; }
    div.card small { opacity: .95; font-size: 13px; display: block; margin-top: 6px; line-height: 1.4; }
    span.badge { display: inline-block; margin-top: 8px; padding: 2px 8px; border-radius: 6px; color: white;
                 font-size: 12px; font-weight: bold; }
    div[data-testid="stMetric"] { background: rgba(127,140,141,0.08); border-radius: 12px; padding: 10px 14px; }
</style>
""", unsafe_allow_html=True)

# La page est déjà en français : on interdit la traduction automatique du navigateur (Chrome / Google Traduction).
# Cette traduction modifie la page dans le dos de Streamlit et provoque l'erreur
# « NotFoundError : Failed to execute 'removeChild' on 'Node' » lors des mises à jour (check-out, paiement…).
st.components.v1.html("""
<script>
try {
    var doc = window.parent.document;
    doc.documentElement.setAttribute("lang", "fr");
    doc.documentElement.setAttribute("translate", "no");
    doc.documentElement.classList.add("notranslate");
    if (!doc.querySelector('meta[name="google"]')) {
        var m = doc.createElement("meta"); m.name = "google"; m.content = "notranslate"; doc.head.appendChild(m);
    }
} catch (e) {}
</script>
""", height=0)

if st.session_state.get("_flash"):
    st.toast(st.session_state.pop("_flash"), icon="✅")


# =====================================================================
# AUTHENTIFICATION (cookie signé : impossible de se donner le rôle admin en modifiant le cookie)
# =====================================================================
def signer(valeur: str, compte: dict) -> str:
    """Signature HMAC. La clé inclut l'empreinte du mot de passe du compte : changer un mot de passe
    déconnecte automatiquement tous les appareils restés connectés avec ce compte."""
    cle = f"{COOKIE_SECRET}|{empreinte_compte(compte)}".encode()
    return hmac.new(cle, valeur.encode(), hashlib.sha256).hexdigest()[:32]


def creer_cookie_session(compte: dict) -> str:
    exp = int(time_mod.time()) + COOKIE_JOURS * 86400
    return f"{compte['login']}|{exp}|{signer(compte['login'] + '|' + str(exp), compte)}"


def compte_depuis_cookie(contenu):
    """Format « identifiant|expiration|signature ». Refuse un cookie modifié, expiré, d'un compte désactivé
    ou signé avant un changement de mot de passe."""
    try:
        login, exp, sig = str(contenu).split("|", 2)
        compte = trouver_compte(login)
        if (compte and compte["actif"] and int(exp) > time_mod.time()
                and hmac.compare_digest(sig, signer(f"{login}|{exp}", compte))):
            return compte
    except Exception:
        pass
    return None


@st.cache_resource
def echecs_connexion() -> dict:
    """Échecs de connexion récents, partagés entre toutes les sessions (anti-force brute)."""
    return {}


MAX_ECHECS, FENETRE_ECHECS = 5, 600  # 5 essais ratés -> blocage 10 minutes


def connexion_bloquee(identifiant: str) -> int:
    """Retourne le nombre de secondes de blocage restantes (0 si pas bloqué)."""
    maintenant_s = time_mod.time()
    essais = [t for t in echecs_connexion().get(identifiant, []) if maintenant_s - t < FENETRE_ECHECS]
    echecs_connexion()[identifiant] = essais
    if len(essais) >= MAX_ECHECS:
        return int(FENETRE_ECHECS - (maintenant_s - essais[0]))
    return 0


cookie_manager = stx.CookieManager(key="cookie_manager")
expiration = datetime.now() + timedelta(days=COOKIE_JOURS)

for cle_init, val_init in (("auth", False), ("role", None), ("user_name", ""), ("login", ""),
                           ("page_active", PAGES[0]), ("appart_cible", None),
                           ("selected_app", None), ("editing_search_id", None),
                           ("alarme_muette", False)):
    if cle_init not in st.session_state:
        st.session_state[cle_init] = val_init


def ouvrir_session(compte: dict):
    st.session_state.auth = True
    st.session_state.login = compte["login"]
    st.session_state.role = compte["role"]
    st.session_state.user_name = compte["nom"]


def deconnecter():
    for nom_cookie_a_suppr in ("auth_session", "auth_role", "auth_user_name"):  # (les 2 derniers : anciennes versions)
        try:
            cookie_manager.delete(nom_cookie_a_suppr, key=f"del_{nom_cookie_a_suppr}")
        except Exception:
            pass
    st.session_state.auth, st.session_state.role, st.session_state.user_name, st.session_state.login = False, None, "", ""
    st.session_state.pop("derniere_activite", None)
    st.session_state.page_active = PAGES[0]
    time_mod.sleep(0.5)
    st.rerun()


if not st.session_state.auth:
    compte_cookie = compte_depuis_cookie(cookie_manager.get(cookie="auth_session"))
    if compte_cookie:
        ouvrir_session(compte_cookie)
else:
    # À chaque affichage : un compte désactivé ou supprimé est déconnecté, un changement de rôle s'applique.
    compte_actuel = trouver_compte(st.session_state.login)
    if not compte_actuel or not compte_actuel["actif"]:
        deconnecter()
    ouvrir_session(compte_actuel)

if not st.session_state.auth:
    if st.session_state.pop("_info_deconnexion", None):
        st.info("🔒 Vous avez été déconnecté après une période d'inactivité. Reconnectez-vous pour continuer.")
    col_login, col_photo = st.columns([1, 1.5], gap="large")
    with col_photo:
        if PHOTO_CHAMBRE:
            st.image(PHOTO_CHAMBRE, use_container_width=True,
                     caption="Appartements meublés – climatisés, cuisine et salon équipés")
    with col_login:
        if LOGO_APP:
            st.image(LOGO_APP, width=260)
        else:
            st.title("🔐 Résidence PARADISO")
        st.markdown("#### 🔐 Connexion")
        st.markdown("Connectez-vous avec **votre** identifiant personnel (demandez-le à la Direction).")
        with st.form("login_form"):
            u = st.text_input("Identifiant")
            p = st.text_input("Mot de passe", type="password")
            if st.form_submit_button("Se connecter 🚀", use_container_width=True, type="primary"):
                ident = u.strip().lower()
                attente = connexion_bloquee(ident)
                compte = trouver_compte(ident)
                if attente:
                    st.error(f"⛔ Trop d'essais ratés. Réessayez dans {attente // 60 + 1} minute(s).")
                elif compte and compte["actif"] and verifier_connexion(compte, p):
                    echecs_connexion().pop(ident, None)
                    ouvrir_session(compte)
                    journaliser("Connexion", "utilisateurs", compte["login"], "")
                    cookie_manager.set("auth_session", creer_cookie_session(compte), expires_at=expiration, key="set_session")
                    time_mod.sleep(0.5)
                    st.rerun()
                else:
                    echecs_connexion().setdefault(ident, []).append(time_mod.time())
                    time_mod.sleep(1)  # ralentit les essais automatiques
                    st.error("❌ Identifiants incorrects, ou compte désactivé.")
    st.stop()


def formulaire_changement_mdp(cle: str, impose: bool = False):
    """Changement de son propre mot de passe (les comptes du tableau « utilisateurs » uniquement)."""
    with st.form(f"form_mdp_{cle}", clear_on_submit=True):
        actuel = "" if impose else st.text_input("Mot de passe actuel", type="password")
        nouveau = st.text_input("Nouveau mot de passe", type="password", help="8 caractères minimum, lettres et chiffres")
        confirmation = st.text_input("Confirmez le nouveau mot de passe", type="password")
        ok = st.form_submit_button("Changer le mot de passe 🔑", type="primary", use_container_width=True)
    if not ok:
        return
    compte = trouver_compte(st.session_state.login)
    erreur = mdp_valide(nouveau)
    if not impose and not verifier_connexion(compte, actuel):
        st.error("Mot de passe actuel incorrect.")
    elif erreur:
        st.error(erreur)
    elif nouveau != confirmation:
        st.error("Les deux nouveaux mots de passe ne sont pas identiques.")
    elif changer_mdp(compte["login"], nouveau):
        st.cache_data.clear()
        # Nouveau cookie : l'ancien est devenu invalide avec le changement de mot de passe
        cookie_manager.set("auth_session", creer_cookie_session(trouver_compte(compte["login"])),
                           expires_at=expiration, key=f"set_session_{cle}")
        st.success("✅ Mot de passe changé.")
        time_mod.sleep(0.8)
        st.rerun()


compte_session = trouver_compte(st.session_state.login)
if compte_session.get("a_changer"):
    st.title("🔑 Choisissez votre mot de passe")
    st.info(f"Bonjour **{esc(compte_session['nom'])}**. Vous utilisez un mot de passe provisoire donné par la Direction : "
            "choisissez-en un personnel que vous seul connaissez.")
    col_mdp, _ = st.columns([1.2, 2])
    with col_mdp:
        formulaire_changement_mdp("impose", impose=True)
        if st.button("Se déconnecter"):
            deconnecter()
    st.stop()


def delai_deconnexion() -> int:
    """Minutes d'inactivité avant déconnexion automatique (0 = jamais). Réglable dans ADMINISTRATION."""
    return max(0, int(num(parametres().get("DECONNEXION_AUTO_MIN"), DECONNEXION_AUTO_DEFAUT)))


# Déconnexion automatique : un poste de réception laissé ouvert ne reste pas accessible à n'importe qui.
# Les rafraîchissements automatiques (toutes les 60 s) ne comptent pas comme une activité.
_rerun_auto = st.session_state.pop("_rerun_auto", False)
_derniere = st.session_state.get("derniere_activite")
if _derniere and delai_deconnexion() and time_mod.time() - _derniere > delai_deconnexion() * 60:
    st.session_state["_info_deconnexion"] = True
    deconnecter()
if not _rerun_auto or not _derniere:
    st.session_state.derniere_activite = time_mod.time()


# =====================================================================
# APPLICATION (utilisateur connecté)
# =====================================================================
est_admin = st.session_state.role == "admin"
bloques, occupes, a_venir = obtenir_etats()
now_bf = maintenant()

# ---------- Barre latérale ----------
if LOGO_APP:
    st.sidebar.image(LOGO_APP, width=190)
_titre_menu = "" if LOGO_APP else "### Résidence PARADISO\n"
st.sidebar.markdown(f"{_titre_menu}👤 **{esc(st.session_state.user_name)}** (`{st.session_state.login}`)  \n"
                    f"Rôle : `{st.session_state.role.upper()}`")
st.sidebar.info(f"📍 Ouagadougou : {now_bf:%d/%m/%Y – %H:%M}")

if est_admin and not CONFIG["API_TOKEN"]:
    st.sidebar.warning("🔓 SheetDB n'est pas protégé par un jeton : toute personne connaissant l'adresse de l'API "
                       "peut lire les fiches clients. Ajoutez SHEETDB_TOKEN dans les Secrets.")
if est_admin and compte_session.get("super") and lister_utilisateurs().empty:
    st.sidebar.info("👥 Créez un compte pour chaque employé dans ⚙️ ADMINISTRATION › Utilisateurs.")

_nb_att = nb_en_attente()
if _nb_att > 0:
    st.sidebar.warning(f"📴 {_nb_att} modification(s) en attente de synchronisation.")
    if st.sidebar.button("🔄 Synchroniser maintenant", use_container_width=True):
        reste = rejouer_file_attente()
        st.cache_data.clear()
        st.toast("Synchronisation terminée." if reste == 0 else f"Toujours hors ligne ({reste} en attente).",
                 icon="✅" if reste == 0 else "⚠️")
        st.rerun()
if est_admin and nb_rejets() > 0:
    st.sidebar.error(f"❗ {nb_rejets()} écriture(s) refusée(s) par SheetDB : voir ⚙️ ADMINISTRATION.")

pages_visibles = PAGES if est_admin else [p for p in PAGES if p not in ("⚙️ ADMINISTRATION", "📈 RAPPORT PDF")]
if st.session_state.page_active not in pages_visibles:
    st.session_state.page_active = pages_visibles[0]


def sync_menu():
    st.session_state.page_active = st.session_state._menu_radio


st.sidebar.radio("Navigation", pages_visibles, index=pages_visibles.index(st.session_state.page_active),
                 key="_menu_radio", on_change=sync_menu)

st.sidebar.toggle("🔕 Couper le son des alertes", key="alarme_muette")

if not compte_session.get("super"):
    with st.sidebar.popover("🔑 Mon mot de passe", use_container_width=True):
        formulaire_changement_mdp("sidebar")

if st.sidebar.button("Se déconnecter 🚪", use_container_width=True):
    deconnecter()

# ---------- Bandeau : dernière occupation (moins de 24 h) ----------
_notifs = _lire_json(NOTIFICATION_OCCUPATION_FILE)
if _notifs:
    n0 = _notifs[0]
    try:
        recente = (now_bf - CONFIG["TZ_BF"].localize(datetime.strptime(n0["timestamp"], "%d/%m/%Y %H:%M"))) < timedelta(hours=24)
    except Exception:
        recente = False
    if recente and n0.get("type") == "reservation":
        st.info(f"📅 **{n0['timestamp']}** : **{n0['appart']}** réservé par **{n0['employe']}** "
                f"(client : **{n0['client']}**, du {n0['de']} au {n0['ds']}).")
    elif recente:
        st.info(f"📢 **{n0['timestamp']}** : **{n0['appart']}** marqué **OCCUPÉ** par **{n0['employe']}** "
                f"(client : **{n0['client']}**, du {n0['de']} au {n0['ds']}).")

# ---------- Alerte check-out (à partir de 10h55) ----------
alertes = calculer_alertes(occupes)
for app_name, info in alertes:
    st.error(f"🔔 **CHECK-OUT** : le séjour de **{info['client']}** ({app_name}) expire le **{info['fin']}**. "
             "Mettez fin au séjour ou prolongez-le.")


def quand_arrivee(r: dict) -> str:
    j = (r["debut"] - aujourdhui()).days
    if j == 1:
        return "demain"
    if j == 0:
        return "aujourd'hui"
    if j < 0:
        return f"le {r['debut']:%d/%m/%Y} (date dépassée)"
    return f"le {r['debut']:%d/%m/%Y}"


def actions_reservation(r: dict, cle: str):
    """Boutons d'une réservation : confirmer, check-in (le jour J), annuler (avec confirmation)."""
    k = f"{cle}_{r['id_sej']}"
    c1, c2, c3 = st.columns(3)
    if r["statut"] == "Réservé":
        if c1.button("✅ Oui, toujours d'actualité", key=f"rconf_{k}", type="primary", use_container_width=True):
            patch_sejour(r["id_sej"], {"Statut": "Confirmé"}, action="Réservation confirmée")
            pause_et_relancer(message=f"Réservation de {r['client']} confirmée ({r['appart']}).")
    else:
        c1.success("✔️ Confirmée")
    if r["arrivee_due"]:
        occupe_par = occupes.get(r["appart"])
        bloque = r["appart"] in bloques or occupe_par is not None
        if c2.button("🛎️ Client arrivé (check-in)", key=f"rin_{k}", use_container_width=True, disabled=bloque,
                     type="primary" if r["statut"] == "Confirmé" else "secondary",
                     help=("Libérez d'abord l'appartement (check-out du client précédent ou fin de maintenance)."
                           if bloque else "Le séjour commence : il compte désormais dans les bénéfices.")):
            patch_sejour(r["id_sej"], {"Statut": "En cours"}, action="Arrivée du client (check-in)")
            notifier_nouvelle_occupation(r["appart"], r["client"], st.session_state.get("user_name", ""),
                                         f"{r['debut']:%d/%m/%Y}", f"{r['fin']:%d/%m/%Y}")
            pause_et_relancer(message=f"Bienvenue à {r['client']} : {r['appart']} est maintenant occupé.")
    with c3.popover("❌ Non, annuler", use_container_width=True):
        st.markdown(f"Annuler la réservation de **{r['client']}** ({r['appart']}, du {r['debut']:%d/%m/%Y} "
                    f"au {r['fin']:%d/%m/%Y}) ?  \nL'appartement redeviendra **disponible** pour ces dates.")
        if st.button("Oui, annuler la réservation", key=f"rann_{k}", type="primary", use_container_width=True):
            patch_sejour(r["id_sej"], {"Statut": "Annulé"}, action="Réservation annulée")
            save_chat_message(nouveau_message(
                "text", f"❌ **RÉSERVATION ANNULÉE** par **{st.session_state.get('user_name', '')}** : {r['appart']} "
                        f"(client : {r['client']}, du {r['debut']:%d/%m/%Y} au {r['fin']:%d/%m/%Y}) redevient disponible.",
                sender="System"))
            pause_et_relancer(message=f"Réservation annulée : {r['appart']} est de nouveau disponible pour ces dates.")


# ---------- Réservations : question de la veille + arrivées du jour (visible sur toutes les pages) ----------
resa_attention = [r for r in a_venir if r["a_confirmer"] or r["arrivee_due"]]
for r in resa_attention:
    with st.container(border=True):
        tel = f" – Tél : {r['tel']}" if r["tel"] else ""
        if r["a_confirmer"]:
            st.warning(f"📅 **RÉSERVATION À CONFIRMER** : **{r['client']}** doit arriver **{quand_arrivee(r)}** "
                       f"dans **{r['appart']}** (jusqu'au {r['fin']:%d/%m/%Y}){tel}.  \n"
                       "👉 **Cette réservation est-elle toujours d'actualité ?** Appelez le client si besoin.")
        elif r["en_retard"]:
            st.warning(f"⏳ **CLIENT NON ARRIVÉ** : **{r['client']}** était attendu {quand_arrivee(r)} dans "
                       f"**{r['appart']}**{tel}. Faites le check-in s'il arrive, sinon annulez la réservation.")
        else:
            st.info(f"🛎️ **ARRIVÉE ATTENDUE AUJOURD'HUI** : **{r['client']}** dans **{r['appart']}** "
                    f"(jusqu'au {r['fin']:%d/%m/%Y}){tel}.")
        actions_reservation(r, "bandeau")


def signature_etat(bl: dict, occ: dict, al: list, av: list) -> str:
    """Résumé de l'état des appartements : s'il change, l'écran doit être rafraîchi."""
    parties = [f"M:{a}" for a in sorted(bl)]
    parties += [f"R:{r['id_sej']}:{r['statut']}:{r['a_confirmer']}:{r['arrivee_due']}" for r in av]
    parties += [f"O:{a}:{i['id_sej']}:{i['retard']}:{i['depart_aujourdhui']}:{i['paiement']}" for a, i in sorted(occ.items())]
    parties += [f"A:{a}" for a, _ in al]
    return "|".join(parties)


def jouer_alarme(jeton: str):
    """Bips sonores. Le jeton change chaque minute : le navigateur rejoue alors le son."""
    st.components.v1.html(f"""
    <!-- {jeton} -->
    <script>
    (function () {{
        try {{
            var ctx = new (window.AudioContext || window.webkitAudioContext)();
            var bip = function (delai, freq) {{
                setTimeout(function () {{
                    if (ctx.state === 'suspended') {{ ctx.resume(); }}
                    var o = ctx.createOscillator(), g = ctx.createGain();
                    o.type = 'sine'; o.frequency.setValueAtTime(freq, ctx.currentTime);
                    g.gain.setValueAtTime(0.5, ctx.currentTime);
                    g.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + 0.5);
                    o.connect(g); g.connect(ctx.destination); o.start(); o.stop(ctx.currentTime + 0.5);
                }}, delai);
            }};
            [0, 1500, 3000, 4500, 6000].forEach(function (d) {{ bip(d, 880); bip(d + 250, 1174.66); }});
        }} catch (e) {{ console.log("Erreur audio :", e); }}
    }})();
    </script>
    """, height=0)


st.session_state.sig_etat = signature_etat(bloques, occupes, alertes, a_venir)
_fragment = getattr(st, "fragment", None) or getattr(st, "experimental_fragment")


@_fragment(run_every=60)
def veille_automatique():
    """Toutes les 60 s, sans recharger la page (les formulaires en cours de saisie ne sont plus effacés) :
    - si l'état a changé (nouveau client enregistré par un collègue, 10h55 atteint, check-out…), l'écran se met à jour ;
    - tant qu'une alerte est active, le son est rejoué chaque minute (sauf si « Couper le son » est activé)."""
    derniere = st.session_state.get("derniere_activite")
    if derniere and delai_deconnexion() and time_mod.time() - derniere > delai_deconnexion() * 60:
        st.session_state["_rerun_auto"] = True
        st.rerun()  # la page complète se relance et déconnecte l'utilisateur inactif
    bl, occ, av = obtenir_etats()
    al = calculer_alertes(occ)
    if signature_etat(bl, occ, al, av) != st.session_state.get("sig_etat"):
        st.session_state["_rerun_auto"] = True
        st.rerun()
    # Réservation à confirmer : bip aussi, mais seulement en journée (8h-21h)
    resa_a_confirmer = any(r["a_confirmer"] for r in av) and 8 <= maintenant().hour < 21
    if (al or resa_a_confirmer) and not st.session_state.get("alarme_muette"):
        jouer_alarme(maintenant().strftime("%Y%m%d%H%M"))


veille_automatique()


# =====================================================================
# 1. TABLEAU DE BORD
# =====================================================================
def reservations_de(app: str) -> list:
    return sorted((r for r in a_venir if r["appart"] == app), key=lambda r: r["debut"])


def ligne_resa(app: str, exclure_due: bool = False) -> str:
    """Petite mention « 📅 Réservé dès le … » sur la carte de l'appartement."""
    futures = [r for r in reservations_de(app) if not (exclure_due and r["arrivee_due"])]
    if not futures:
        return ""
    r = futures[0]
    plus = f" (+{len(futures) - 1})" if len(futures) > 1 else ""
    return f"<br><span class='resa'>📅 Réservé dès le {r['debut']:%d/%m}{plus}</span>"


def carte_appartement(app: str) -> str:
    if app in bloques:
        return (f"<div class='card card-maintenance'><h3>{esc(app)}</h3><p>❌ Maintenance</p>"
                f"<small>{esc(bloques[app])}</small>{ligne_resa(app)}</div>")
    if app in occupes:
        info = occupes[app]
        paye = est_paye(info["paiement"])
        badge = (f"<span class='badge' style='background:{'#27ae60' if paye else '#c0392b'}'>"
                 f"{'Payé (' + esc(info['mode_paiement']) + ')' if paye else 'Non payé'}</span>")
        if info["retard"]:
            classe, titre, detail = "card-retard", "⚠️ Retard libération", f"Devait libérer le :<br>{info['fin']}"
        elif info["depart_aujourdhui"]:
            classe, titre, detail = "card-depart-today", "🟡 Départ aujourd'hui", f"Avant 11h00 :<br>{info['fin']}"
        else:
            classe, titre, detail = "card-occupe", "🔴 Occupé", f"Libre le :<br>{info['fin']}"
        return (f"<div class='card {classe}'><h3>{esc(app)}</h3><p>{titre}</p>"
                f"<small>{esc(info['client'])}<br>{detail}</small>{badge}{ligne_resa(app)}</div>")
    attendus = [r for r in reservations_de(app) if r["arrivee_due"]]
    if attendus:
        r = attendus[0]
        etat = "✔️ confirmée" if r["statut"] == "Confirmé" else "à confirmer"
        return (f"<div class='card card-reserve'><h3>{esc(app)}</h3><p>🔵 Arrivée attendue</p>"
                f"<small>{esc(r['client'])}<br>Réservation {etat}<br>jusqu'au {r['fin']:%d/%m/%Y}</small>"
                f"{ligne_resa(app, exclure_due=True)}</div>")
    return (f"<div class='card card-libre'><h3>{esc(app)}</h3><p>🟢 Libre</p><small>Prêt à accueillir</small>"
            f"{ligne_resa(app)}</div>")


LEGENDE_HTML = ("<div class='legende'>"
                "<span><i style='background:#27ae60'></i>Libre</span>"
                "<span><i style='background:#5dade2'></i>Réservé</span>"
                "<span><i style='background:#1f4e9c'></i>Réservation confirmée / arrivée attendue</span>"
                "<span><i style='background:#e67e22'></i>Occupé</span>"
                "<span><i style='background:#f1c40f'></i>Départ aujourd'hui</span>"
                "<span><i style='background:#8e44ad'></i>Retard de libération</span>"
                "<span><i style='background:#95a5a6'></i>Maintenance</span></div>")


def planning_html(nb_jours: int = 14) -> str:
    """Grille appartements × jours : qui dort où chaque nuit (nuit du jour J au J+1)."""
    jours = [aujourdhui() + timedelta(days=i) for i in range(nb_jours)]
    jours_fr = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"]
    df_s = charger("sejours")
    sejours = []
    if not df_s.empty and "Statut" in df_s.columns:
        for _, r in df_s.iterrows():
            st_eff = statut_effectif(r)
            e, s_ = parse_date(r.get("Date_Entree")), parse_date(r.get("Date_Sortie"))
            if st_eff in STATUTS_ACTIFS and e and s_:
                sejours.append((str(r.get("Appartement")), e, s_, st_eff, str(r.get("Client_Nom", ""))))
    tete = "".join(f"<th class='{'auj' if j == aujourdhui() else ''}'>{jours_fr[j.weekday()]}<br>{j:%d/%m}</th>"
                   for j in jours)
    lignes = []
    for app in CONFIG["APPARTEMENTS"]:
        cellules = []
        for j in jours:
            occ = next((x for x in sejours if x[0] == app and x[1] <= j < x[2]), None)
            if occ:
                classe = {"En cours": "oc", "Réservé": "re", "Confirmé": "co"}[occ[3]]
                nom = occ[4].split()[0] if occ[4].split() else "?"
                cellules.append(f"<td class='{classe}' title='{esc(occ[4])} ({esc(occ[3])})'>{esc(nom[:9])}</td>")
            elif app in bloques and j == aujourdhui():
                cellules.append("<td class='mt' title='Maintenance'>🔧</td>")
            else:
                cellules.append("<td class='li'>·</td>")
        lignes.append(f"<tr><td class='app'>{esc(app)}</td>{''.join(cellules)}</tr>")
    return (f"<div class='planning'><table><tr><th>Appart.</th>{tete}</tr>{''.join(lignes)}</table></div>")


if st.session_state.page_active == "🏠 Tableau de bord":
    st.header("🏢 Cockpit de gestion – Résidence PARADISO")

    # Indicateurs rapides
    nb_total = len(CONFIG["APPARTEMENTS"])
    nb_occ = sum(1 for a in CONFIG["APPARTEMENTS"] if a in occupes)
    nb_maint = sum(1 for a in CONFIG["APPARTEMENTS"] if a in bloques and a not in occupes)
    nb_impayes = sum(1 for i in occupes.values() if not est_paye(i["paiement"]))
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Taux d'occupation", f"{nb_occ / nb_total:.0%}", f"{nb_occ}/{nb_total} occupés", delta_color="off")
    k2.metric("Appartements libres", nb_total - nb_occ - nb_maint)
    k3.metric("Réservations à venir", len(a_venir))
    k4.metric("En maintenance", nb_maint)
    k5.metric("Séjours non payés", nb_impayes, delta_color="off")
    nb_departs = sum(1 for i in occupes.values() if i["depart_aujourdhui"] or i["retard"])
    nb_arrivees = sum(1 for r in a_venir if r["arrivee_due"])
    st.caption(f"📌 **Aujourd'hui** : {nb_departs} départ(s) à gérer · {nb_arrivees} arrivée(s) attendue(s) · "
               f"{sum(1 for r in a_venir if r['a_confirmer'])} réservation(s) à confirmer")

    # Recherche rapide
    search_query = st.text_input("🔍 Recherche rapide (nom, téléphone, appartement, n° de pièce)",
                                 placeholder="Rechercher un séjour en cours ou passé…")
    if search_query:
        df_sejours = charger("sejours")
        df_res = filtrer_recherche(df_sejours, search_query)
        if df_res.empty:
            st.info("Aucun séjour trouvé pour cette recherche.")
        else:
            st.markdown(f"##### Résultats ({len(df_res)}) :")
            for _, row in df_res.head(8).iterrows():
                r1, r2, r3, r4 = st.columns([2, 1.6, 1.6, 1])
                r1.markdown(f"**{row.get('Client_Nom', '')}** ({row.get('Tel_Client', '')})")
                r2.markdown(f"🏠 {row.get('Appartement', '')} | {row.get('Date_Entree', '')} → {row.get('Date_Sortie', '')}")
                r3.markdown(f"`{row.get('Statut', '')}` | `{row.get('Paiement', '')}` ({row.get('Mode_Paiement', 'Espèces')})")
                if r4.button("✏️ Modifier", key=f"search_edit_{row.get('id')}", use_container_width=True):
                    st.session_state.editing_search_id = row.get("id")
                    st.rerun()
            if st.session_state.editing_search_id:
                sel = df_sejours[df_sejours["id"] == st.session_state.editing_search_id]
                if not sel.empty:
                    st.markdown(f"### ✏️ Modification du séjour de **{sel.iloc[0].get('Client_Nom')}**")
                    if formulaire_edition_sejour(sel.iloc[0], "search"):
                        st.session_state.editing_search_id = None
                        pause_et_relancer(1.0)
        st.divider()

    # Cartes d'état
    cols = st.columns(len(CONFIG["APPARTEMENTS"]))
    if st.session_state.selected_app not in CONFIG["APPARTEMENTS"]:
        st.session_state.selected_app = CONFIG["APPARTEMENTS"][0]
    for i, app in enumerate(CONFIG["APPARTEMENTS"]):
        with cols[i]:
            st.markdown(carte_appartement(app), unsafe_allow_html=True)
            actif = st.session_state.selected_app == app
            if st.button(f"⭐ {app} (sélectionné)" if actif else f"⚙️ Gérer {app}", key=f"select_{app}",
                         use_container_width=True, type="primary" if actif else "secondary"):
                st.session_state.selected_app = app
                st.session_state.editing_search_id = None
                st.rerun()

    st.markdown(LEGENDE_HTML, unsafe_allow_html=True)

    with st.expander("🗓️ Planning des 14 prochains jours (occupations et réservations)", expanded=True):
        st.markdown(planning_html(14), unsafe_allow_html=True)
        st.caption("Chaque case = une nuit. Survolez une case pour voir le nom complet du client.")
        if a_venir:
            st.markdown(f"**📅 Réservations à venir ({len(a_venir)})**")
            st.dataframe(pd.DataFrame([{
                "Appartement": r["appart"], "Client": r["client"], "Arrivée": f"{r['debut']:%d/%m/%Y}",
                "Départ": f"{r['fin']:%d/%m/%Y}", "Nuits": (r["fin"] - r["debut"]).days,
                "État": "✔️ Confirmée" if r["statut"] == "Confirmé" else "🕓 À confirmer la veille",
                "Paiement": r["paiement"], "Enregistrée par": r["employe"]} for r in a_venir]),
                use_container_width=True, hide_index=True)
        else:
            st.caption("Aucune réservation à venir.")

    selected_app = st.session_state.selected_app
    st.markdown(f"### ⚙️ Contrôle : **{selected_app}**")

    resas_app = reservations_de(selected_app)
    if resas_app:
        with st.expander(f"📅 Réservations de {selected_app} ({len(resas_app)})", expanded=True):
            for r in resas_app:
                etat = "✔️ confirmée" if r["statut"] == "Confirmé" else "🕓 à confirmer la veille"
                st.markdown(f"**{r['client']}** – du **{r['debut']:%d/%m/%Y}** au **{r['fin']:%d/%m/%Y}** "
                            f"({(r['fin'] - r['debut']).days} nuit(s)) – {etat} – {r['paiement']}")
                actions_reservation(r, f"panneau_{selected_app}")

    # --- Appartement en maintenance ---
    if selected_app in bloques:
        st.warning(f"Appartement bloqué pour maintenance. Motif : **{bloques[selected_app]}**")
        c_m1, c_m2 = st.columns(2)
        with c_m1:
            if st.button("🟢 Rendre disponible (fin de maintenance)", key=f"m_dispo_{selected_app}",
                         use_container_width=True, type="primary"):
                actualiser_maintenance(selected_app, "Disponible (Fin de maintenance)", "")
                pause_et_relancer(message=f"{selected_app} est de nouveau disponible.")
        with c_m2:
            new_reason = st.text_input("Modifier le motif :", value=bloques[selected_app], key=f"m_reason_{selected_app}")
            if st.button("Sauvegarder le motif", key=f"m_save_{selected_app}", use_container_width=True):
                actualiser_maintenance(selected_app, "Inaccessible", new_reason)
                pause_et_relancer(message="Motif mis à jour.")

    # --- Appartement occupé ---
    elif selected_app in occupes:
        info = occupes[selected_app]
        paye = est_paye(info["paiement"])
        if info["retard"]:
            st.error("🚨 **RETARD DE LIBÉRATION (passé 11h00)** : faites le check-out ou prolongez le séjour.")
        elif info["depart_aujourdhui"]:
            st.warning("⏰ **Départ prévu aujourd'hui à 11h00** : vérifiez le départ ou la prolongation.")

        c_info, c_actions = st.columns([1.5, 1])
        md = lambda v: str(v).replace("|", "/")  # un « | » dans un nom casserait le tableau
        with c_info:
            st.markdown(f"""
| | |
|:--|:--|
| **Client** | {md(info['client'])} |
| **Téléphone** | {md(info['tel'])} |
| **Entrée** | {info['debut']} |
| **Libération prévue** | {info['fin']} |
| **Montant total** | {fmt_f(info['montant'])} |
| **Paiement** | {'🟢 Payé' if paye else '🔴 Non payé'} ({info['mode_paiement']}) |
| **Employé** | {md(info['employe_nom']) or '—'} |
""")
            if st.checkbox("✏️ Modifier / prolonger ce séjour", key=f"chk_edit_{selected_app}"):
                df_sejours = charger("sejours")
                sel = df_sejours[df_sejours["id"] == info["id_sej"]] if not df_sejours.empty else pd.DataFrame()
                if not sel.empty and formulaire_edition_sejour(sel.iloc[0], f"inline_{selected_app}",
                                                               appart_fixe=selected_app, avec_statut=False):
                    pause_et_relancer()

        with c_actions:
            st.markdown("**Actions :**")
            if not paye:
                mode_enc = st.selectbox("Mode de règlement", MODES_PAIEMENT,
                                        index=MODES_PAIEMENT.index(info["mode_paiement"]) if info["mode_paiement"] in MODES_PAIEMENT else 0,
                                        key=f"mode_enc_{selected_app}")
                if st.button("Valider le paiement 💸", key=f"pay_{selected_app}", use_container_width=True, type="primary"):
                    patch_sejour(info["id_sej"], {"Paiement": "Payé", "Mode_Paiement": mode_enc}, action="Paiement validé")
                    pause_et_relancer(message="✅ Paiement validé !")

            st.download_button("🖨️ Télécharger le reçu PDF", data=generer_recu_pdf(info, selected_app),
                               file_name=f"Recu_{selected_app}.pdf", mime="application/pdf",
                               key=f"dl_{selected_app}", use_container_width=True)

            tel_wa = re.sub(r"\D", "", info["tel"])
            msg = (f"Bonjour {info['client']}, voici le récapitulatif de votre séjour à {selected_app} (Résidence PARADISO). "
                   f"Montant total : {fmt_f(info['montant'])}. Paiement : {info['paiement']} ({info['mode_paiement']}).")
            if tel_wa:
                st.link_button("📱 Envoyer le récapitulatif (WhatsApp)",
                               f"https://wa.me/{tel_wa}?text={urllib.parse.quote(msg)}", use_container_width=True)

            with st.popover("💸 Déclarer une dépense", use_container_width=True):
                with st.form(f"dep_form_{selected_app}", clear_on_submit=True):
                    motif_dep = st.text_input("Motif *", placeholder="Ex : climatisation / plomberie")
                    montant_dep = st.number_input("Montant (F CFA) *", min_value=100, step=100)
                    if st.form_submit_button("Valider la dépense"):
                        if motif_dep.strip():
                            if sauver({"id": f"DEP-{uuid.uuid4().hex[:5].upper()}", "Date": str(aujourdhui()),
                                       "Motif": motif_dep.strip(), "Montant": montant_dep, "Appartement": selected_app,
                                       "Mois": now_bf.strftime("%m-%Y")}, "depenses"):
                                pause_et_relancer(message="Dépense enregistrée !")
                        else:
                            st.warning("Veuillez saisir le motif.")

            with st.popover("📅 Réserver pour une date future", use_container_width=True):
                formulaire_enregistrement(f"resa_occ_{selected_app}", [selected_app], reservation=True)

            st.write("")
            confirmer = st.checkbox("Je confirme le départ du client", key=f"conf_out_{selected_app}")
            if not paye:
                st.caption("⚠️ Séjour non payé : validez le paiement avant le check-out si le client a réglé.")
            if st.button("🏁 Mettre fin au séjour (check-out)", key=f"fin_{selected_app}",
                         use_container_width=True, disabled=not confirmer):
                # Départ anticipé : on raccourcit le séjour. Départ en retard : on garde la date prévue
                # (sinon le reçu affichait des nuits en plus au même montant). Jamais avant la date d'entrée.
                d_sortie_finale = min(aujourdhui(), info["_d_sor"])
                if info["_d_ent"]:
                    d_sortie_finale = max(d_sortie_finale, info["_d_ent"])
                patch_sejour(info["id_sej"], {"Statut": "Terminé", "Date_Sortie": str(d_sortie_finale)}, action="Check-out")
                pause_et_relancer(message=f"Séjour terminé pour {selected_app}.")

    # --- Appartement libre ---
    else:
        prochaine = next((r for r in resas_app if not r["arrivee_due"]), None)
        if any(r["arrivee_due"] for r in resas_app):
            st.info(f"🛎️ Un client est attendu dans **{selected_app}** : faites le check-in ci-dessus à son arrivée.")
        else:
            st.success(f"L'appartement **{selected_app}** est libre.")
        if prochaine:
            max_nuits = (prochaine["debut"] - aujourdhui()).days
            st.caption(f"⚠️ Réservé à partir du {prochaine['debut']:%d/%m/%Y} : un client présent aujourd'hui "
                       f"peut rester au plus **{max_nuits} nuit(s)**.")
        tab_reg, tab_resa, tab_maint = st.tabs(["📝 Client présent (arrivée maintenant)",
                                                "📅 Réservation (date future)", "🔧 Mettre en maintenance"])
        with tab_reg:
            formulaire_enregistrement(f"dash_{selected_app}", [selected_app])
        with tab_resa:
            formulaire_enregistrement(f"resa_{selected_app}", [selected_app], reservation=True)
        with tab_maint:
            with st.form(f"maint_form_{selected_app}"):
                rais_m = st.text_area("Observations / motif du blocage", height=110, placeholder="Ex : panne de climatisation…")
                if st.form_submit_button("Bloquer pour maintenance 🛠️", use_container_width=True):
                    actualiser_maintenance(selected_app, "Inaccessible", rais_m or "Maintenance technique")
                    pause_et_relancer(message=f"{selected_app} bloqué pour maintenance.")


# =====================================================================
# 2. ENREGISTREMENT CLIENT
# =====================================================================
elif st.session_state.page_active == "📝 Enregistrement Client":
    st.header("📝 Nouvelle fiche client")
    type_enreg = st.radio("Que voulez-vous faire ?", ["🛎️ Le client est là (arrivée maintenant)",
                                                       "📅 Réserver pour une date future"], horizontal=True)
    if type_enreg.startswith("📅"):
        possibles = [a for a in CONFIG["APPARTEMENTS"] if a not in bloques]
        st.caption("La réservation apparaîtra pour toute l'équipe dans le planning. La veille de l'arrivée, "
                   "l'application demandera si elle est toujours d'actualité. Elle ne compte dans les bénéfices "
                   "qu'à l'arrivée du client.")
        if not possibles:
            st.error("⚠️ Tous les appartements sont en maintenance.")
        else:
            st.markdown(planning_html(14), unsafe_allow_html=True)
            st.write("")
            formulaire_enregistrement("page_resa", possibles, avec_scan=True, reservation=True)
    else:
        libres = [a for a in CONFIG["APPARTEMENTS"] if a not in bloques and a not in occupes]
        if not libres:
            st.error("⚠️ Tous les appartements sont occupés ou en maintenance.")
        else:
            idx = libres.index(st.session_state.appart_cible) if st.session_state.appart_cible in libres else 0
            st.caption(f"Appartements libres : {', '.join(libres)}")
            formulaire_enregistrement("page", libres, idx, avec_scan=True)


# =====================================================================
# 3. HISTORIQUE DES SÉJOURS
# =====================================================================
elif st.session_state.page_active == "🗂️ Historique des Séjours":
    st.header("🗂️ Historique des séjours")
    st.caption("Recherchez un client, modifiez ses informations ou générez ses documents (même après son départ).")

    df_sejours = charger("sejours")
    if df_sejours.empty:
        st.info("Aucun séjour enregistré pour le moment.")
    else:
        if "Date_Entree" in df_sejours.columns:
            df_sejours = df_sejours.sort_values(by="Date_Entree", ascending=False)

        f1, f2, f3 = st.columns([2, 1, 1])
        search_query = f1.text_input("🔍 Nom, téléphone, appartement ou n° de pièce")
        filtre_statut = f2.selectbox("Statut", ["Tous"] + STATUTS_SEJOUR)
        filtre_paiement = f3.selectbox("Paiement", ["Tous", "Payé", "Non Payé"])

        df_filtered = filtrer_recherche(df_sejours, search_query)
        if filtre_statut != "Tous" and "Statut" in df_filtered.columns and not df_filtered.empty:
            df_filtered = df_filtered[df_filtered.apply(statut_effectif, axis=1) == filtre_statut]
        if filtre_paiement != "Tous" and "Paiement" in df_filtered.columns:
            masque_p = df_filtered["Paiement"].apply(est_paye).astype(bool)
            df_filtered = df_filtered[masque_p if filtre_paiement == "Payé" else ~masque_p]

        st.caption(f"{len(df_filtered)} séjour(s) affiché(s)")

        # Le registre de police ne contient que les clients réellement arrivés (pas les réservations ni les annulations)
        df_police = (df_filtered[~df_filtered.apply(statut_effectif, axis=1).isin(STATUTS_HORS_CA)]
                     if not df_filtered.empty and "Statut" in df_filtered.columns else df_filtered)
        with st.expander("🚓 Registre de police officiel (pour les autorités)", expanded=False):
            st.markdown("Registre des clients **arrivés** de la liste ci-dessus (sans les réservations), "
                        "à transmettre à la Police nationale.")
            p1, p2 = st.columns(2)
            p1.download_button("📄 Registre de police (PDF)",
                               data=generer_registre_police_pdf(df_police, "GLOBAL"),
                               file_name=f"Registre_Police_Paradiso_{now_bf:%Y%m%d}.pdf",
                               mime="application/pdf", type="primary", use_container_width=True)
            cols_police = ["Client_Nom", "Date_Naissance", "Provenance", "Piece_Type", "Piece_Num", "Tel_Client",
                           "Date_Entree", "Date_Sortie", "Appartement", "Raison", "Employe_Nom"]
            p2.download_button("📊 Registre de police (CSV Excel)",
                               data=df_police[[c for c in cols_police if c in df_police.columns]].to_csv(index=False, encoding="utf-8-sig"),
                               file_name=f"Registre_Police_Paradiso_{now_bf:%Y%m%d}.csv",
                               mime="text/csv", use_container_width=True)

        if df_filtered.empty:
            st.warning("Aucun résultat.")
        else:
            libelles = {
                str(r.get("id")): f"{r.get('Client_Nom', 'Inconnu')} | {r.get('Appartement', '?')} | "
                                  f"du {r.get('Date_Entree', '')} | [{r.get('Statut', '')}]"
                for _, r in df_filtered.iterrows()
            }
            selected_id = st.selectbox("Sélectionnez un séjour :", list(libelles.keys()), format_func=lambda k: libelles[k])
            selected_row = df_sejours[df_sejours["id"].astype(str) == selected_id].iloc[0]

            st.subheader(f"Détails : {selected_row.get('Client_Nom', '')}")
            d1, d2, d3, d4 = st.columns(4)
            d1.metric("Appartement", str(selected_row.get("Appartement", "")))
            d2.metric("Montant", fmt_f(num(selected_row.get("Montant_Total")), " F"))
            d3.metric("Paiement", "Payé" if est_paye(selected_row.get("Paiement")) else "Non payé")
            d4.metric("Statut", statut_effectif(selected_row))

            d_e, d_s = parse_date(selected_row.get("Date_Entree")), parse_date(selected_row.get("Date_Sortie"))
            info_recu = {
                "client": str(selected_row.get("Client_Nom", "")), "tel": str(selected_row.get("Tel_Client", "")),
                "debut": f"{d_e:%d/%m/%Y}" if d_e else str(selected_row.get("Date_Entree", "")),
                "fin": f"{d_s:%d/%m/%Y}" if d_s else str(selected_row.get("Date_Sortie", "")),
                "nuits": max(1, (d_s - d_e).days) if d_e and d_s else None,
                "montant": num(selected_row.get("Montant_Total")),
                "paiement": str(selected_row.get("Paiement", "Non Payé")),
                "mode_paiement": str(selected_row.get("Mode_Paiement", "") or "Espèces"),
            }
            b1, b2 = st.columns(2)
            b1.download_button("🖨️ Reçu PDF", data=generer_recu_pdf(info_recu, str(selected_row.get("Appartement", ""))),
                               file_name=f"Recu_{selected_row.get('Appartement', '')}_{selected_row.get('Client_Nom', '')}.pdf",
                               mime="application/pdf", type="primary", use_container_width=True)
            b2.download_button("🚓 Fiche de police individuelle (PDF)", data=generer_fiche_police_pdf(selected_row.to_dict()),
                               file_name=f"Fiche_Police_{selected_row.get('Client_Nom', '')}.pdf",
                               mime="application/pdf", use_container_width=True)

            scan_path_val = str(selected_row.get("Piece_Scan_Path", "") or "").strip()
            if scan_path_val and os.path.exists(scan_path_val):
                st.image(scan_path_val, caption=f"Pièce d'identité ({selected_row.get('Piece_Type', 'Document')})", width=380)

            with st.expander("✏️ Modifier ce séjour", expanded=False):
                if formulaire_edition_sejour(selected_row, "hist"):
                    pause_et_relancer()

            if est_admin:
                with st.expander("📜 Historique des modifications de ce séjour", expanded=False):
                    df_j = charger("journal")
                    if not df_j.empty and "Ligne" in df_j.columns:
                        df_j = df_j[(df_j["Ligne"].astype(str) == selected_id) & (df_j["Onglet"].astype(str) == "sejours")]
                    if df_j.empty:
                        st.caption("Aucune modification enregistrée (le journal existe depuis cette version).")
                    else:
                        st.dataframe(df_j.sort_values("Date", ascending=False)[["Date", "Utilisateur", "Action", "Details"]],
                                     use_container_width=True, hide_index=True)


# =====================================================================
# 4. DÉPENSES & MAINTENANCE
# =====================================================================
elif st.session_state.page_active == "🛠️ Dépenses & Maintenance":
    st.header("🛠️ Gestion logistique")
    tab1, tab2 = st.tabs(["💸 Trésorerie (sorties)", "🛠️ Suivi maintenance"])

    with tab1:
        with st.form("form_depenses", clear_on_submit=True):
            c1, c2 = st.columns(2)
            motif = c1.text_input("Motif de la dépense *", placeholder="Ex : facture d'électricité")
            mont = c1.number_input("Montant (F CFA) *", min_value=1, step=500)
            cible = c2.selectbox("Imputer à", ["Général (Fond de Caisse)"] + CONFIG["APPARTEMENTS"])
            date_dep = c2.date_input("Date de la dépense", value=aujourdhui())
            if st.form_submit_button("Décaisser les fonds 💸", type="primary"):
                if not motif.strip():
                    st.warning("Veuillez saisir le motif.")
                elif sauver({"id": f"DEP-{uuid.uuid4().hex[:5].upper()}", "Date": str(date_dep), "Motif": motif.strip(),
                             "Montant": mont, "Appartement": "Général" if cible.startswith("Général") else cible,
                             "Mois": date_dep.strftime("%m-%Y")}, "depenses"):
                    st.toast("Sortie de caisse enregistrée.", icon="💵")
                    st.cache_data.clear()

        df_dep = charger("depenses")
        mois_courant = now_bf.strftime("%m-%Y")
        if not df_dep.empty and {"Mois", "Montant"}.issubset(df_dep.columns):
            dep_mois = df_dep[df_dep["Mois"] == mois_courant]
            st.metric(f"Dépenses du mois ({mois_courant})", fmt_f(depenses_mois(df_dep, mois_courant)))
            if not dep_mois.empty:
                st.dataframe(dep_mois[[c for c in ["Date", "Motif", "Appartement", "Montant"] if c in dep_mois.columns]],
                             use_container_width=True, hide_index=True)

    with tab2:
        st.write("Un appartement déclaré **Inaccessible** ne peut plus être attribué à un nouveau client.")
        m1, m2 = st.columns(2)
        app_m = m1.selectbox("Appartement", CONFIG["APPARTEMENTS"])
        stat_m = m1.selectbox("Nouvel état", ["Inaccessible", "Disponible (Fin de maintenance)"])
        rais_m = m2.text_area("Observations / motif", height=110, placeholder="Ex : climatiseur abîmé, technicien commandé.")
        if st.button("Actualiser la maintenance 🛠️", use_container_width=True, type="primary"):
            actualiser_maintenance(app_m, stat_m, rais_m)
            st.toast(f"État de {app_m} mis à jour.", icon="🔧")
            st.cache_data.clear()
            st.rerun()
        st.markdown("##### État actuel")
        st.dataframe(pd.DataFrame([{"Appartement": a,
                                    "État": "❌ Maintenance" if a in bloques else ("🔴 Occupé" if a in occupes else "🟢 Libre"),
                                    "Prochaine réservation": (f"{reservations_de(a)[0]['debut']:%d/%m/%Y} ({reservations_de(a)[0]['client']})"
                                                              if reservations_de(a) else ""),
                                    "Motif": bloques.get(a, "")} for a in CONFIG["APPARTEMENTS"]]),
                     use_container_width=True, hide_index=True)


# =====================================================================
# 5. ADMINISTRATION
# =====================================================================
elif st.session_state.page_active == "⚙️ ADMINISTRATION":
    if not est_admin:
        st.error("⛔ Zone réservée à la Direction.")
    else:
        st.header("⚙️ Centre de contrôle")
        if nb_rejets() > 0:
            with st.expander(f"❗ Écritures refusées par SheetDB ({nb_rejets()})", expanded=True):
                st.caption("Ces modifications sont enregistrées en local mais SheetDB les a refusées "
                           "(colonne manquante dans la feuille, ligne introuvable…). Corrigez la feuille Google puis "
                           "renvoyez-les, ou supprimez-les de cette liste.")
                conn_r = sqlite3.connect(DB_PATH)
                try:
                    st.dataframe(pd.read_sql_query("SELECT qid, created, method, code, erreur, payload FROM sync_rejets ORDER BY qid", conn_r),
                                 use_container_width=True, hide_index=True)
                finally:
                    conn_r.close()
                r1, r2 = st.columns(2)
                if r1.button("🔁 Remettre en file et renvoyer", use_container_width=True):
                    conn_r = sqlite3.connect(DB_PATH)
                    try:
                        conn_r.execute("INSERT INTO sync_queue (method, url, payload, created) "
                                       "SELECT method, url, payload, created FROM sync_rejets ORDER BY qid")
                        conn_r.execute("DELETE FROM sync_rejets")
                        conn_r.commit()
                    finally:
                        conn_r.close()
                    rejouer_file_attente()
                    pause_et_relancer(0.3)
                if r2.button("🗑️ Vider la liste", use_container_width=True):
                    conn_r = sqlite3.connect(DB_PATH)
                    try:
                        conn_r.execute("DELETE FROM sync_rejets")
                        conn_r.commit()
                    finally:
                        conn_r.close()
                    st.rerun()
        tab_tables, tab_users, tab_tarifs, tab_journal = st.tabs(
            ["🗃️ Tables", "👥 Utilisateurs", "💰 Tarifs", "📜 Journal des modifications"])

        with tab_tables:
            onglet = st.selectbox("Table", ["sejours", "depenses", "maintenance", "cumul_ca_corrections"])
            df = charger(onglet)
            if df.empty:
                st.info(f"La table « {onglet} » est vide.")
            else:
                st.dataframe(df, use_container_width=True, hide_index=True)
                st.download_button("📥 Exporter cette table (CSV)", data=df.to_csv(index=False, encoding="utf-8-sig"),
                                   file_name=f"{onglet}_{now_bf:%Y%m%d}.csv", mime="text/csv")
                id_col = {"maintenance": "Appartement", "cumul_ca_corrections": "Mois"}.get(onglet, "id")
                if id_col not in df.columns:
                    st.warning(f"Colonne « {id_col} » introuvable dans cette table.")
                else:
                    # Libellé lisible pour choisir la ligne
                    def libelle_ligne(v):
                        r = df[df[id_col].astype(str) == v].iloc[0]
                        if onglet == "sejours":
                            return f"{v} – {r.get('Client_Nom', '')} – {r.get('Appartement', '')} – {r.get('Date_Entree', '')}"
                        if onglet == "depenses":
                            return f"{v} – {r.get('Date', '')} – {r.get('Motif', '')} – {fmt_f(num(r.get('Montant')), ' F')}"
                        return v

                    ids = df[id_col].astype(str).tolist()
                    sel = st.selectbox("Choisir la ligne", ids, format_func=libelle_ligne, key=f"sel_admin_{onglet}")
                    ligne_sel = df[df[id_col].astype(str) == sel].iloc[0]

                    tab_mod, tab_sup = st.tabs(["✏️ Modifier la ligne", "🗑️ Supprimer la ligne"])

                    with tab_mod:
                        st.caption(f"Modifiez les champs voulus puis enregistrez. La ligne n'est pas supprimée. "
                                   f"L'identifiant ({id_col}) ne peut pas être changé.")
                        CHAMPS_NUM = {"Montant", "Montant_Total", "Commission", "Cumul"}
                        CHAMPS_DATE = {"Date", "Date_Entree", "Date_Sortie", "Date_Naissance"}
                        CHOIX = {
                            "Statut": STATUTS_SEJOUR if onglet == "sejours" else ["Inaccessible", "Disponible (Fin de maintenance)"],
                            "Paiement": ["Non Payé", "Payé"], "Mode_Paiement": MODES_PAIEMENT, "Piece_Type": PIECES,
                            "Appartement": CONFIG["APPARTEMENTS"] + (["Général"] if onglet == "depenses" else []),
                        }
                        with st.form(f"admin_edit_{onglet}_{sel}"):
                            nouvelles = {}
                            champs = [c for c in df.columns if c != id_col]
                            grille = st.columns(3)
                            for i, col in enumerate(champs):
                                actuel = ligne_sel.get(col, "")
                                actuel = "" if actuel is None or (isinstance(actuel, float) and pd.isna(actuel)) else actuel
                                with grille[i % 3]:
                                    if col in CHAMPS_NUM:
                                        nouvelles[col] = st.number_input(col, value=float(num(actuel)), step=500.0, format="%.0f")
                                    elif col in CHAMPS_DATE and parse_date(actuel):
                                        nouvelles[col] = str(st.date_input(col, value=parse_date(actuel), min_value=date(1920, 1, 1)))
                                    elif col in CHOIX and not (onglet == "maintenance" and col == "Appartement"):
                                        options = list(CHOIX[col])
                                        if str(actuel) and str(actuel) not in options:
                                            options.insert(0, str(actuel))
                                        nouvelles[col] = st.selectbox(col, options, index=options.index(str(actuel)) if str(actuel) in options else 0)
                                    elif col in ("Raison", "Motif", "Note"):
                                        nouvelles[col] = st.text_area(col, value=str(actuel), height=80)
                                    else:
                                        nouvelles[col] = st.text_input(col, value=str(actuel))
                            maj_mois = False
                            if onglet in ("sejours", "depenses"):
                                maj_mois = st.checkbox("Recalculer automatiquement le mois (Mois) à partir de la date", value=True)
                            enregistrer = st.form_submit_button("💾 ENREGISTRER LES MODIFICATIONS", type="primary", use_container_width=True)

                        if enregistrer:
                            if maj_mois:
                                d_ref = parse_date(nouvelles.get("Date_Entree" if onglet == "sejours" else "Date"))
                                if d_ref:
                                    nouvelles["Mois"] = d_ref.strftime("%m-%Y")
                            dates_ok = True
                            if onglet == "sejours":
                                d_e, d_s = parse_date(nouvelles.get("Date_Entree")), parse_date(nouvelles.get("Date_Sortie"))
                                if d_e and d_s and d_s <= d_e:
                                    st.error("⛔ La date de sortie doit être après la date d'entrée.")
                                    dates_ok = False
                            # On n'envoie que les champs réellement modifiés
                            changes = {k: v for k, v in nouvelles.items()
                                       if str(v) != str(ligne_sel.get(k, "")) and not (k in CHAMPS_NUM and num(v) == num(ligne_sel.get(k)))}
                            changes = {k: (int(v) if k in CHAMPS_NUM and float(v).is_integer() else v) for k, v in changes.items()}
                            if not dates_ok:
                                pass
                            elif not changes:
                                st.info("Aucune modification détectée.")
                            elif patch_ligne(onglet, id_col, sel, changes):
                                pause_et_relancer(message=f"✅ Ligne modifiée : {', '.join(changes)}")

                    with tab_sup:
                        st.warning(f"Suppression définitive de : **{libelle_ligne(sel)}**")
                        ok = st.checkbox("Je confirme la suppression définitive", key=f"conf_sup_{onglet}_{sel}")
                        if st.button("SUPPRIMER 🗑️", type="primary", disabled=not ok):
                            if supprimer_ligne(onglet, id_col, sel):
                                st.toast("Ligne supprimée.", icon="✅")
                                st.cache_data.clear()
                                st.rerun()

        # ---------------- UTILISATEURS ----------------
        with tab_users:
            st.caption("Un compte par personne : chaque action est enregistrée au nom de celui qui l'a faite. "
                       "Le compte « admin » (mot de passe dans les Secrets) reste le compte de secours de la Direction.")
            df_u = lister_utilisateurs()
            if df_u.empty:
                st.info("Aucun compte employé pour l'instant. Créez-en un ci-dessous.")
            else:
                st.dataframe(df_u[[c for c in ["login", "nom", "role", "actif", "a_changer", "cree_le"] if c in df_u.columns]]
                             .rename(columns={"login": "Identifiant", "nom": "Nom", "role": "Rôle", "actif": "Actif",
                                              "a_changer": "Mot de passe provisoire", "cree_le": "Créé le"}),
                             use_container_width=True, hide_index=True)

            u1, u2 = st.columns(2)
            with u1:
                st.markdown("##### ➕ Nouveau compte")
                with st.form("form_nouvel_utilisateur", clear_on_submit=True):
                    n_login = st.text_input("Identifiant *", placeholder="ex : awa.ouedraogo",
                                            help="Lettres minuscules, chiffres, point, tiret. Sans espace ni accent.")
                    n_nom = st.text_input("Nom & prénom *")
                    n_role = st.selectbox("Rôle", ["employe", "admin"],
                                          format_func=lambda r: "Employé(e)" if r == "employe" else "Direction (admin)")
                    mdp_propose = f"Paradiso-{secrets_mod.randbelow(9000) + 1000}"
                    n_mdp = st.text_input("Mot de passe provisoire *", value=mdp_propose,
                                          help="À donner à l'employé : il devra le changer à sa première connexion.")
                    creer = st.form_submit_button("Créer le compte", type="primary", use_container_width=True)
                if creer:
                    n_login = n_login.strip().lower()
                    erreur = mdp_valide(n_mdp)
                    if not re.fullmatch(r"[a-z0-9._-]{3,30}", n_login):
                        st.error("Identifiant invalide (3 à 30 caractères : a-z, 0-9, point, tiret).")
                    elif trouver_compte(n_login):
                        st.error("Cet identifiant existe déjà.")
                    elif not n_nom.strip():
                        st.error("Indiquez le nom de la personne.")
                    elif erreur:
                        st.error(erreur)
                    elif sauver({"login": n_login, "nom": n_nom.strip(), "role": n_role, "mdp_hash": hacher_mdp(n_mdp),
                                 "actif": "Oui", "a_changer": "Oui", "cree_le": maintenant().strftime("%d/%m/%Y %H:%M")},
                                "utilisateurs", action="Compte créé"):
                        st.success(f"✅ Compte « {n_login} » créé. Mot de passe provisoire : **{n_mdp}**")
                        st.cache_data.clear()

            with u2:
                st.markdown("##### ✏️ Modifier un compte")
                if df_u.empty:
                    st.caption("—")
                else:
                    logins = df_u["login"].astype(str).tolist()
                    sel_u = st.selectbox("Compte", logins, key="sel_user",
                                         format_func=lambda l: f"{l} – {df_u[df_u['login'].astype(str) == l].iloc[0].get('nom', '')}")
                    cu = trouver_compte(sel_u)
                    est_moi = sel_u == st.session_state.login
                    with st.form(f"form_modif_user_{sel_u}"):
                        m_nom = st.text_input("Nom & prénom", value=cu["nom"])
                        m_role = st.selectbox("Rôle", ["employe", "admin"], index=1 if cu["role"] == "admin" else 0,
                                              format_func=lambda r: "Employé(e)" if r == "employe" else "Direction (admin)",
                                              disabled=est_moi)
                        m_actif = st.toggle("Compte actif", value=cu["actif"], disabled=est_moi,
                                            help="Un compte désactivé est déconnecté immédiatement, sur tous ses appareils.")
                        maj_u = st.form_submit_button("💾 Enregistrer", use_container_width=True)
                    if maj_u:
                        modifs = {"nom": m_nom.strip() or cu["nom"]}
                        if not est_moi:
                            modifs.update({"role": m_role, "actif": "Oui" if m_actif else "Non"})
                        patch_ligne("utilisateurs", "login", sel_u, modifs, action="Compte modifié")
                        pause_et_relancer(message="✅ Compte mis à jour.")

                    with st.expander("🔑 Réinitialiser le mot de passe"):
                        nouveau_prov = st.text_input("Nouveau mot de passe provisoire",
                                                     value=f"Paradiso-{secrets_mod.randbelow(9000) + 1000}", key=f"reset_{sel_u}")
                        if st.button("Réinitialiser", key=f"btn_reset_{sel_u}", use_container_width=True):
                            erreur = mdp_valide(nouveau_prov)
                            if erreur:
                                st.error(erreur)
                            elif changer_mdp(sel_u, nouveau_prov, a_changer=True, action="Mot de passe réinitialisé"):
                                st.success(f"✅ Nouveau mot de passe provisoire : **{nouveau_prov}** "
                                           "(l'employé est déconnecté et devra le changer).")
                                st.cache_data.clear()

        # ---------------- TARIFS ----------------
        with tab_tarifs:
            params = parametres()
            st.caption("Ces tarifs s'appliquent aux **nouveaux** séjours. Les séjours déjà enregistrés gardent leur montant.")
            with st.form("form_tarifs"):
                t_general = st.number_input("Tarif général par nuit (F CFA)", min_value=0, step=500,
                                            value=int(prix_nuitee(None, params)))
                st.markdown("**Tarif propre à un appartement** (0 = utiliser le tarif général)")
                cols_t = st.columns(len(CONFIG["APPARTEMENTS"]))
                t_apparts = {}
                for i, a in enumerate(CONFIG["APPARTEMENTS"]):
                    t_apparts[a] = cols_t[i].number_input(a, min_value=0, step=500,
                                                          value=int(num(params.get(f"PRIX_NUITEE:{a}"), 0)))
                t_comm = st.number_input("Commission des démarcheurs (%)", min_value=0.0, max_value=100.0, step=0.5,
                                         value=float(taux_commission(params) * 100))
                enreg_t = st.form_submit_button("💾 Enregistrer les tarifs", type="primary", use_container_width=True)
            if enreg_t:
                if t_general <= 0:
                    st.error("Le tarif général doit être supérieur à 0.")
                else:
                    a_ecrire = {"PRIX_NUITEE": str(int(t_general)), "TAUX_COMMISSION_PCT": f"{t_comm:g}"}
                    a_ecrire.update({f"PRIX_NUITEE:{a}": (str(int(v)) if v > 0 else "") for a, v in t_apparts.items()})
                    nb = 0
                    for cle_p, val_p in a_ecrire.items():
                        if _differe(params.get(cle_p, ""), val_p):
                            enregistrer_parametre(cle_p, val_p)
                            nb += 1
                    st.cache_data.clear()
                    st.success(f"✅ {nb} réglage(s) mis à jour." if nb else "Aucun changement.")
            st.markdown("##### 🔒 Sécurité")
            with st.form("form_securite"):
                delai = st.number_input("Déconnexion automatique après … minutes sans activité (0 = jamais)",
                                        min_value=0, max_value=720, step=5, value=delai_deconnexion(),
                                        help="Protège les fiches clients si un poste reste ouvert sans surveillance.")
                if st.form_submit_button("💾 Enregistrer", use_container_width=True):
                    enregistrer_parametre("DECONNEXION_AUTO_MIN", str(int(delai)))
                    st.cache_data.clear()
                    st.success("✅ Réglage enregistré." if delai else "✅ Déconnexion automatique désactivée.")
            st.markdown("##### Tarifs appliqués actuellement")
            st.dataframe(pd.DataFrame([{"Appartement": a, "Prix / nuit": fmt_f(prix_nuitee(a, params), " F"),
                                        "Origine": "propre" if num(params.get(f"PRIX_NUITEE:{a}"), 0) > 0 else "tarif général"}
                                       for a in CONFIG["APPARTEMENTS"]]), use_container_width=True, hide_index=True)

        # ---------------- JOURNAL ----------------
        with tab_journal:
            df_j = charger("journal")
            if df_j.empty or "Date" not in df_j.columns:
                st.info("Le journal est vide pour l'instant.")
            else:
                df_j = df_j.sort_values("Date", ascending=False)
                j1, j2, j3, j4 = st.columns([1.2, 1.2, 1, 1.6])
                f_user = j1.selectbox("Utilisateur", ["Tous"] + sorted(df_j["Utilisateur"].dropna().astype(str).unique()))
                f_action = j2.selectbox("Action", ["Toutes"] + sorted(df_j["Action"].dropna().astype(str).unique()))
                f_periode = j3.selectbox("Période", ["7 derniers jours", "30 derniers jours", "Tout"])
                f_texte = j4.text_input("🔍 Rechercher (client, montant, id…)")
                vue = df_j
                if f_user != "Tous":
                    vue = vue[vue["Utilisateur"].astype(str) == f_user]
                if f_action != "Toutes":
                    vue = vue[vue["Action"].astype(str) == f_action]
                if f_periode != "Tout":
                    jours = 7 if f_periode.startswith("7") else 30
                    vue = vue[vue["Date"].astype(str) >= f"{aujourdhui() - timedelta(days=jours)}"]
                if f_texte.strip():
                    q = f_texte.strip().lower()
                    vue = vue[(vue["Details"].astype(str) + " " + vue["Ligne"].astype(str)).str.lower().str.contains(q, regex=False)]
                st.caption(f"{len(vue)} entrée(s)")
                st.dataframe(vue[[c for c in ["Date", "Utilisateur", "Action", "Onglet", "Ligne", "Details"] if c in vue.columns]],
                             use_container_width=True, hide_index=True,
                             column_config={"Details": st.column_config.TextColumn("Détails (avant → après)", width="large")})
                st.download_button("📥 Exporter le journal (CSV)", data=vue.to_csv(index=False, encoding="utf-8-sig"),
                                   file_name=f"journal_{now_bf:%Y%m%d}.csv", mime="text/csv")


# =====================================================================
# 6. RAPPORT PDF (bilan mensuel)
# =====================================================================
elif st.session_state.page_active == "📈 RAPPORT PDF":
    if not est_admin:
        st.error("⛔ Zone de comptabilité confidentielle (Direction uniquement).")
    else:
        st.header("📈 Bilan comptable mensuel")
        df_s = charger("sejours")
        df_d = charger("depenses")
        mois_list = lister_mois(df_s, df_d)

        if not mois_list:
            st.info("Aucune donnée disponible pour le moment.")
        else:
            sel_m = st.selectbox("Période", mois_list,
                                 format_func=lambda m: f"{MOIS_FR.get(m[:2], m[:2]).capitalize()} {m[3:]} ({m})")
            m_num, year = map(int, sel_m.split("-"))

            d_m = df_d[df_d["Mois"] == sel_m].copy() if (not df_d.empty and "Mois" in df_d.columns) else pd.DataFrame()
            dep = depenses_mois(df_d, sel_m)
            det = details_mois(df_s, m_num, year)
            ca, ca_paye, ca_attente, comm = det["ca"], det["ca_paye"], det["ca_attente"], det["comm"]
            df_s_mois = pd.DataFrame(det["lignes"])
            net = ca - comm - dep

            st.markdown(f"### Résultat du mois ({sel_m})")
            f1, f2, f3, f4, f5 = st.columns(5)
            f1.metric("CA global (prorata)", fmt_f(ca, " F"))
            f2.metric("Dont encaissé", fmt_f(ca_paye, " F"))
            f3.metric("Commissions", fmt_f(comm, " F"))
            f4.metric("Dépenses", fmt_f(dep, " F"))
            f5.metric("Bénéfice net", fmt_f(net, " F"))
            if ca_attente > 0:
                st.caption(f"⏳ CA en attente de paiement : {fmt_f(ca_attente)}")

            # --- Cumul du bénéfice net ---
            df_cumul = calculer_historique_cumul(df_s, df_d, mois_list)
            ligne_cumul = df_cumul[df_cumul["Mois"] == sel_m] if not df_cumul.empty else pd.DataFrame()
            cumul_ca, cumul_calcule, cumul_corrige = None, None, False
            if not ligne_cumul.empty:
                lc = ligne_cumul.iloc[0]
                cumul_ca, cumul_calcule, cumul_corrige = float(lc["Cumul retenu"]), float(lc["Cumul calculé"]), bool(lc["Corrigé"])

            st.markdown("---")
            st.subheader("📊 Cumul du bénéfice net")
            st.caption("Chaque mois : CA − commissions − dépenses = net du mois, ajouté au cumul des mois précédents.")
            if cumul_ca is None:
                st.info("Cumul indisponible pour cette période.")
            else:
                cc1, cc2 = st.columns([1, 1.4])
                with cc1:
                    st.metric(f"Cumul net à fin {sel_m}" + (" (corrigé ✏️)" if cumul_corrige else ""), fmt_f(cumul_ca, " F"),
                              delta=(f"{cumul_ca - cumul_calcule:+,.0f} F vs calculé".replace(",", " ") if cumul_corrige else None))
                    if cumul_corrige:
                        st.caption(f"Valeur calculée automatiquement : {fmt_f(cumul_calcule)}")
                with cc2:
                    with st.form(f"form_cumul_{sel_m}"):
                        st.markdown(f"**✏️ Corriger le cumul de {sel_m}**")
                        st.caption("La valeur saisie devient le cumul de ce mois et sert de base aux mois suivants.")
                        v_corr = st.number_input("Cumul net corrigé (F CFA)", step=1000, value=int(round(cumul_ca)))
                        n_corr = st.text_input("Motif de la correction", value=charger_corrections_cumul().get(sel_m, {}).get("note", ""))
                        bb1, bb2 = st.columns(2)
                        save_corr = bb1.form_submit_button("💾 Enregistrer", use_container_width=True)
                        reset_corr = bb2.form_submit_button("↩️ Revenir au calcul auto", use_container_width=True, disabled=not cumul_corrige)
                    if save_corr:
                        enregistrer_correction_cumul(sel_m, v_corr, n_corr)
                        st.toast("Cumul corrigé.", icon="✅")
                        st.rerun()
                    if reset_corr:
                        supprimer_correction_cumul(sel_m)
                        st.toast("Correction supprimée.", icon="↩️")
                        st.rerun()

                with st.expander("📜 Historique du cumul mois par mois"):
                    df_aff = df_cumul.copy()
                    for col in ["CA du mois", "Commissions", "Dépenses", "Net du mois", "Cumul calculé", "Cumul retenu"]:
                        df_aff[col] = df_aff[col].map(lambda v: fmt_f(v, " F"))
                    st.dataframe(df_aff, use_container_width=True, hide_index=True)

            st.markdown("---")
            t1, t2 = st.columns(2)
            with t1:
                st.subheader("📋 Séjours du mois")
                if not df_s_mois.empty:
                    aff = df_s_mois.copy()
                    aff["Montant"] = aff["Montant"].map(lambda v: fmt_f(v, " F"))
                    st.dataframe(aff, use_container_width=True, hide_index=True)
                else:
                    st.info("Aucun séjour sur cette période.")
            with t2:
                st.subheader("📉 Dépenses du mois")
                if not d_m.empty:
                    st.dataframe(d_m[[c for c in ["Date", "Motif", "Appartement", "Montant"] if c in d_m.columns]],
                                 use_container_width=True, hide_index=True)
                else:
                    st.info("Aucune dépense sur cette période.")

            # --- Graphiques ---
            st.markdown("---")
            st.subheader("📊 Analyse de performance")
            if not HAS_PLOTLY:
                st.warning("⚠️ Plotly n'est pas installé : ajoutez `plotly` dans `requirements.txt`, puis redémarrez l'application.")
            else:
                g1, g2 = st.columns(2)
                with g1:
                    st.markdown("##### 📈 CA mensuel (prorata des nuitées)")
                    if not df_cumul.empty:
                        df_g = df_cumul[["Mois", "CA du mois", "Dépenses", "Net du mois"]].melt(id_vars="Mois", var_name="Indicateur", value_name="Montant")
                        fig = px.bar(df_g, x="Mois", y="Montant", color="Indicateur", barmode="group",
                                     color_discrete_map={"CA du mois": "#2980b9", "Dépenses": "#e74c3c", "Net du mois": "#27ae60"},
                                     labels={"Montant": "F CFA", "Mois": ""})
                        fig.update_layout(margin=dict(l=20, r=20, t=30, b=20), height=320, legend_title_text="")
                        st.plotly_chart(fig, use_container_width=True)
                with g2:
                    st.markdown("##### 🏆 CA total par appartement")
                    if not df_s.empty and {"Appartement", "Montant_Total"}.issubset(df_s.columns):
                        df_app = (df_s.assign(Montant=pd.to_numeric(df_s["Montant_Total"], errors="coerce").fillna(0))
                                  .groupby("Appartement", as_index=False)["Montant"].sum())
                        fig_app = px.bar(df_app, x="Appartement", y="Montant", text="Montant", color="Appartement",
                                         color_discrete_sequence=px.colors.qualitative.Set2, labels={"Montant": "F CFA"})
                        fig_app.update_traces(texttemplate="%{text:,.0f} F", textposition="outside")
                        fig_app.update_layout(margin=dict(l=20, r=20, t=30, b=20), height=320, showlegend=False)
                        st.plotly_chart(fig_app, use_container_width=True)
                if not df_s.empty and "Mode_Paiement" in df_s.columns:
                    st.markdown("##### 💳 Répartition des modes de paiement (séjours payés)")
                    df_pm = df_s[df_s["Paiement"].apply(est_paye)] if "Paiement" in df_s.columns else df_s
                    df_pm = (df_pm.assign(Montant=pd.to_numeric(df_pm["Montant_Total"], errors="coerce").fillna(0))
                             .groupby("Mode_Paiement", as_index=False)["Montant"].sum())
                    df_pm = df_pm[df_pm["Montant"] > 0]
                    if not df_pm.empty:
                        fig_pm = px.pie(df_pm, values="Montant", names="Mode_Paiement", hole=0.4)
                        fig_pm.update_traces(textinfo="percent+label")
                        fig_pm.update_layout(margin=dict(l=20, r=20, t=20, b=20), height=320)
                        st.plotly_chart(fig_pm, use_container_width=True)

            st.markdown("---")
            st.download_button(
                label=f"📥 TÉLÉCHARGER LE BILAN PDF – {sel_m}",
                data=imprimer_bilan(sel_m, ca, ca_paye, ca_attente, comm, dep, net, d_m, df_s_mois, cumul_ca, cumul_corrige),
                file_name=f"Bilan_Residence_{sel_m}.pdf", mime="application/pdf", type="primary", use_container_width=True)


# =====================================================================
# 7. MESSAGERIE INTERNE
# =====================================================================
elif st.session_state.page_active == "💬 Messagerie Interne":
    st.header("💬 Messagerie de l'équipe")
    st.caption("Échangez avec la Direction et les employés. Chacun peut supprimer ses propres messages ; l'admin peut tout supprimer.")

    messages = get_chat_messages()
    with st.container(height=500):
        if not messages:
            st.info("La discussion est vide. Envoyez le premier message !")
        for msg in messages:
            sender = str(msg.get("sender", "")).lower()
            auteur = msg.get("author") or ""
            if sender == "admin":
                avatar, label = "👨‍💼", f"Direction{' – ' + auteur if auteur else ''}"
            elif sender == "system":
                avatar, label = "🤖", "Système"
            else:
                avatar, label = "👤", auteur or "Employé(e)"
            with st.chat_message(label, avatar=avatar):
                c_msg, c_del = st.columns([0.92, 0.08])
                with c_msg:
                    st.caption(f"**{label}** · {msg.get('timestamp', '')}")
                    if msg.get("type") == "text":
                        st.markdown(msg.get("content", ""))
                    elif msg.get("type") == "image" and os.path.exists(str(msg.get("content"))):
                        st.image(msg["content"], width=300)
                    elif msg.get("type") == "audio" and os.path.exists(str(msg.get("content"))):
                        st.audio(msg["content"])
                    else:
                        st.caption("_(fichier indisponible)_")
                # Lié au compte (et non plus au nom affiché, que n'importe qui pouvait recopier)
                peut_supprimer = est_admin or (msg.get("login") and msg.get("login") == st.session_state.login)
                if peut_supprimer and c_del.button("🗑️", key=f"del_{msg.get('id')}", help="Supprimer ce message"):
                    delete_chat_message(msg.get("id"))
                    st.rerun()

    prompt = st.chat_input("Écrire un message…")
    if prompt and prompt.strip():
        save_chat_message(nouveau_message("text", prompt.strip()))
        st.rerun()

    with st.expander("📎 Envoyer une photo ou une note vocale"):
        c_img, c_aud = st.columns(2)
        with c_img:
            img_file = st.file_uploader("Joindre une image", type=["png", "jpg", "jpeg"])
            if img_file and st.button("Envoyer l'image 🖼️", use_container_width=True):
                chemin = os.path.join(CHAT_MEDIA_DIR, f"{uuid.uuid4().hex}.jpg")
                with open(chemin, "wb") as f:
                    f.write(img_file.getbuffer())
                save_chat_message(nouveau_message("image", chemin))
                st.rerun()
        with c_aud:
            aud_file = st.audio_input("Enregistrer une note vocale")
            if aud_file and st.button("Envoyer le vocal 🎵", use_container_width=True):
                chemin = os.path.join(CHAT_MEDIA_DIR, f"{uuid.uuid4().hex}.wav")
                with open(chemin, "wb") as f:
                    f.write(aud_file.getbuffer())
                save_chat_message(nouveau_message("audio", chemin))
                st.rerun()
