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
import sqlite3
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
st.set_page_config(page_title="Résidence PARADISO - Gestion", page_icon="🏢", layout="wide")


def _secret(cle: str, defaut: str) -> str:
    """Lit une valeur dans st.secrets (Streamlit Cloud > Settings > Secrets), sinon valeur par défaut."""
    try:
        return str(st.secrets[cle])
    except Exception:
        return defaut


CONFIG = {
    "API_URL": _secret("API_URL", "https://sheetdb.io/api/v1/2a307403dpyom"),
    "PRIX_NUITEE": 15000,
    "TAUX_COMMISSION": 0.10,
    "APPARTEMENTS": ["Appart A1", "Appart A2", "Appart A3", "Appart A4"],
    "TZ_BF": pytz.timezone("Africa/Ouagadougou"),
    "TEL_RESIDENCE": "+226 64 35 35 50",
}

# Identifiants : à placer de préférence dans les Secrets Streamlit (ADMIN_PASSWORD, EMPLOYE_PASSWORD, COOKIE_SECRET)
COMPTES = {
    "admin": {"mdp": _secret("ADMIN_PASSWORD", "patron2024"), "role": "admin"},
    "employe": {"mdp": _secret("EMPLOYE_PASSWORD", "bienvenue"), "role": "employe"},
}
COOKIE_SECRET = _secret("COOKIE_SECRET", "paradiso-changez-cette-cle-secrete")

MODES_PAIEMENT = ["Espèces", "Orange Money", "Moov Money", "Wave"]
PIECES = ["CNI", "Passeport", "Permis", "Carte Séjour"]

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


def est_paye(valeur) -> bool:
    return str(valeur).strip().lower() in ("payé", "paye")


def esc(texte) -> str:
    """Échappe le texte saisi par l'utilisateur avant de l'insérer dans du HTML."""
    return html.escape(str(texte))


def pause_et_relancer(secondes: float = 1.0):
    st.cache_data.clear()
    time_mod.sleep(secondes)
    st.rerun()


def filtrer_recherche(df: pd.DataFrame, requete: str) -> pd.DataFrame:
    """Recherche texte simple (sans expression régulière : '+226...' ne plante plus)."""
    if df.empty or not requete:
        return df
    q = requete.strip().lower()
    masque = pd.Series(False, index=df.index)
    for col in ("Client_Nom", "Tel_Client", "Appartement", "Piece_Num"):
        if col in df.columns:
            masque |= df[col].astype(str).str.lower().str.contains(q, regex=False, na=False)
    return df[masque]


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
    conn.commit()
    conn.close()


init_sqlite_db()

TABLES_AUTORISEES = {"sejours", "depenses", "maintenance", "cumul_ca_corrections"}


def sync_sqlite_from_df(df: pd.DataFrame, onglet: str):
    """Copie (INSERT OR REPLACE) les lignes reçues dans la base locale."""
    if df is None or df.empty or onglet not in TABLES_AUTORISEES:
        return
    conn = sqlite3.connect(DB_PATH)
    try:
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
            elif onglet == "cumul_ca_corrections":
                if not str(r.get("Mois", "")).strip():
                    continue
                conn.execute(
                    "INSERT OR REPLACE INTO cumul_ca_corrections (Mois, Cumul, Note, Date_Modif) VALUES (?, ?, ?, ?)",
                    (str(r.get("Mois")), num(r.get("Cumul")), str(r.get("Note", "") or ""), str(r.get("Date_Modif", "") or "")))
        conn.commit()
    except Exception:
        pass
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
    return s


def _envoyer_api(method: str, url: str, payload=None):
    """Envoie une requête à SheetDB. Retourne la réponse si succès (2xx), sinon None."""
    try:
        r = session_api().request(method, url, json=payload, timeout=5)
        if 200 <= r.status_code < 300 or (method == "DELETE" and r.status_code == 404):
            return r
    except Exception:
        pass
    return None


def nb_en_attente() -> int:
    conn = sqlite3.connect(DB_PATH)
    try:
        return conn.execute("SELECT COUNT(*) FROM sync_queue").fetchone()[0]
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
    """Renvoie les écritures en attente dans l'ordre. S'arrête au premier échec. Retourne le nombre restant."""
    conn = sqlite3.connect(DB_PATH)
    try:
        rows = conn.execute("SELECT qid, method, url, payload FROM sync_queue ORDER BY qid").fetchall()
        for qid, method, url, payload in rows:
            if _envoyer_api(method, url, json.loads(payload) if payload else None) is None:
                break
            conn.execute("DELETE FROM sync_queue WHERE qid = ?", (qid,))
            conn.commit()
        return conn.execute("SELECT COUNT(*) FROM sync_queue").fetchone()[0]
    except Exception:
        return -1
    finally:
        conn.close()


def _ecrire_api(method: str, url: str, payload) -> bool:
    """Écrit vers SheetDB en respectant l'ordre de la file. Met en attente si échec."""
    if nb_en_attente() > 0:
        _mettre_en_attente(method, url, payload)
        envoye = rejouer_file_attente() == 0
    else:
        envoye = _envoyer_api(method, url, payload) is not None
        if not envoye:
            _mettre_en_attente(method, url, payload)
    if not envoye:
        st.toast("⚠️ SheetDB indisponible : enregistré en local, synchronisation automatique au retour du réseau.", icon="📴")
    return envoye


@st.cache_data(ttl=5, show_spinner=False)
def charger(onglet: str) -> pd.DataFrame:
    # Tant que des écritures locales ne sont pas remontées, la base locale fait foi
    if nb_en_attente() > 0 and rejouer_file_attente() != 0:
        return charger_sqlite(onglet)
    try:
        r = session_api().get(f"{CONFIG['API_URL']}?sheet={onglet}", timeout=5)
        if r.status_code == 200:
            df = pd.DataFrame(r.json())
            sync_sqlite_from_df(df, onglet)
            return df
    except Exception:
        pass
    return charger_sqlite(onglet)


def sauver(ligne: dict, onglet: str) -> bool:
    try:
        sync_sqlite_from_df(pd.DataFrame([ligne]), onglet)
    except Exception:
        st.error("❌ Échec de l'enregistrement local.")
        return False
    _ecrire_api("POST", f"{CONFIG['API_URL']}?sheet={onglet}", {"data": [ligne]})
    return True


def patch_sejour(id_sej: str, patch_data: dict) -> bool:
    cols = [k for k in patch_data if k in COLONNES_SEJOURS and k != "id"]
    if not cols:
        return False
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute(f"UPDATE sejours SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?",
                     [patch_data[k] for k in cols] + [id_sej])
        conn.commit()
    except Exception:
        st.error("❌ Échec de la mise à jour locale.")
        return False
    finally:
        conn.close()
    _ecrire_api("PATCH", f"{CONFIG['API_URL']}/id/{urllib.parse.quote(str(id_sej))}?sheet=sejours", {"data": patch_data})
    return True


def supprimer_ligne(onglet: str, colonne: str, valeur: str) -> bool:
    if onglet not in TABLES_AUTORISEES or colonne not in ("id", "Appartement", "Mois"):
        return False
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
    return True


def colonnes_table(onglet: str) -> list:
    if onglet not in TABLES_AUTORISEES:
        return []
    conn = sqlite3.connect(DB_PATH)
    try:
        return [r[1] for r in conn.execute(f"PRAGMA table_info({onglet})").fetchall()]
    finally:
        conn.close()


def patch_ligne(onglet: str, colonne_id: str, valeur_id: str, patch_data: dict) -> bool:
    """Modifie une ligne existante (sans la supprimer) en local puis dans SheetDB."""
    cols_ok = colonnes_table(onglet)
    cols = [k for k in patch_data if k in cols_ok and k != colonne_id]
    if not cols or colonne_id not in cols_ok:
        return False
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
    return True


def actualiser_maintenance(appartement: str, statut: str, raison: str) -> bool:
    sync_sqlite_from_df(pd.DataFrame([{"Appartement": appartement, "Statut": statut, "Raison": raison}]), "maintenance")
    url = f"{CONFIG['API_URL']}/Appartement/{urllib.parse.quote(appartement)}?sheet=maintenance"
    payload = {"data": {"Statut": statut, "Raison": raison}}
    ligne = {"Appartement": appartement, "Statut": statut, "Raison": raison}
    if nb_en_attente() > 0:
        _ecrire_api("PATCH", url, payload)
        return True
    res = _envoyer_api("PATCH", url, payload)
    if res is None:
        _ecrire_api("PATCH", url, payload)  # réseau KO -> file d'attente
    else:
        try:
            maj = int(res.json().get("updated", 1))
        except Exception:
            maj = 1
        if maj == 0:  # ligne inexistante côté SheetDB -> création
            _ecrire_api("POST", f"{CONFIG['API_URL']}?sheet=maintenance", {"data": [ligne]})
    return True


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
    sync_sqlite_from_df(pd.DataFrame([ligne]), "cumul_ca_corrections")
    # Remplacement complet côté SheetDB : fonctionne que la ligne existe ou non, et reste correct si rejoué hors ligne.
    _ecrire_api("DELETE", f"{CONFIG['API_URL']}/Mois/{urllib.parse.quote(mois)}?sheet=cumul_ca_corrections", None)
    _ecrire_api("POST", f"{CONFIG['API_URL']}?sheet=cumul_ca_corrections", {"data": [ligne]})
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
    msgs = get_chat_messages()
    msgs.append(msg)
    _ecrire_json(CHAT_DB_PATH, msgs[-500:])  # on garde les 500 derniers messages


def delete_chat_message(msg_id: str):
    msgs = get_chat_messages()
    cible = next((m for m in msgs if m.get("id") == msg_id), None)
    if cible:
        msgs.remove(cible)
        if cible.get("type") in ("image", "audio"):
            chemin = cible.get("content")
            if chemin and os.path.exists(chemin):
                try:
                    os.remove(chemin)
                except Exception:
                    pass
        _ecrire_json(CHAT_DB_PATH, msgs)


def nouveau_message(type_msg: str, contenu: str, sender: str = None) -> dict:
    return {
        "id": uuid.uuid4().hex,
        "timestamp": maintenant().strftime("%d/%m/%Y à %H:%M"),
        "sender": sender or st.session_state.role,
        "author": "Système" if sender == "System" else st.session_state.get("user_name", ""),
        "type": type_msg,
        "content": contenu,
    }


def notifier_nouvelle_occupation(appart: str, client: str, employe: str, de: str, ds: str):
    emp_str = employe.strip() if employe and employe.strip() else "Employé(e)"
    save_chat_message(nouveau_message(
        "text",
        f"📢 **NOTIFICATION DE SÉJOUR** : l'appartement **{appart}** a été marqué **OCCUPÉ** par **{emp_str}** "
        f"(Client : **{client}**, du {de} au {ds}).",
        sender="System"))
    notifs = _lire_json(NOTIFICATION_OCCUPATION_FILE)
    notifs.insert(0, {
        "id": uuid.uuid4().hex, "appart": appart, "client": client, "employe": emp_str,
        "de": de, "ds": ds, "timestamp": maintenant().strftime("%d/%m/%Y %H:%M"),
    })
    _ecrire_json(NOTIFICATION_OCCUPATION_FILE, notifs[:10])


# =====================================================================
# ÉTAT DES APPARTEMENTS (occupation, maintenance, alertes 11h00)
# =====================================================================
def obtenir_etats() -> tuple:
    df_s = charger("sejours")
    df_m = charger("maintenance")
    now = maintenant()
    bloques, occupes = {}, {}

    if not df_m.empty and "Statut" in df_m.columns:
        for _, row in df_m.iterrows():
            if str(row.get("Statut", "")).strip().lower() == "inaccessible":
                bloques[str(row.get("Appartement"))] = str(row.get("Raison", "") or "Maintenance technique")

    if not df_s.empty and "Statut" in df_s.columns:
        for _, row in df_s[df_s["Statut"] == "En cours"].iterrows():
            d_sor, d_ent = parse_date(row.get("Date_Sortie")), parse_date(row.get("Date_Entree"))
            if not d_sor:
                continue
            h_lib = CONFIG["TZ_BF"].localize(datetime.combine(d_sor, time(11, 0)))
            retard = now >= h_lib
            occupes[str(row.get("Appartement"))] = {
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
            }
    return bloques, occupes


# =====================================================================
# GÉNÉRATION PDF (compatible fpdf 1.7 et fpdf2)
# =====================================================================
def clean_txt(text) -> str:
    return str(text).encode("latin-1", "replace").decode("latin-1")


def pdf_vers_bytes(pdf: FPDF) -> bytes:
    sortie = pdf.output(dest="S")
    if isinstance(sortie, str):  # fpdf 1.7
        return sortie.encode("latin-1", "replace")
    return bytes(sortie)  # fpdf2 renvoie un bytearray


def _entete_residence(pdf: FPDF, titre: str):
    pdf.set_font("Arial", "B", 20)
    pdf.set_text_color(44, 62, 80)
    pdf.cell(0, 12, clean_txt("RÉSIDENCE PARADISO"), ln=True, align="C")
    pdf.set_font("Arial", "", 11)
    pdf.set_text_color(127, 140, 141)
    pdf.cell(0, 6, clean_txt(f"Téléphone de la résidence : {CONFIG['TEL_RESIDENCE']}"), ln=True, align="C")
    pdf.ln(5)
    pdf.set_draw_color(189, 195, 199)
    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.ln(10)
    pdf.set_font("Arial", "B", 14)
    pdf.set_text_color(0, 0, 0)
    pdf.cell(0, 10, clean_txt(titre), ln=True, align="C")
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
    nuits = info.get("nuits") or (montant // CONFIG["PRIX_NUITEE"] if CONFIG["PRIX_NUITEE"] else 0)
    prix_unitaire = montant / nuits if nuits else CONFIG["PRIX_NUITEE"]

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
    pdf.set_font("Arial", "B", 10)
    pdf.cell(100, 5, clean_txt("RÉPUBLIQUE DU BURKINA FASO"))
    pdf.cell(90, 5, clean_txt("RÉSIDENCE PARADISO"), align="R", ln=True)
    pdf.set_font("Arial", "I", 9)
    pdf.cell(100, 5, clean_txt("Unité - Progrès - Justice"))
    pdf.cell(90, 5, clean_txt("Ouagadougou, Burkina Faso"), align="R", ln=True)
    pdf.cell(100, 5, clean_txt("MINISTÈRE DE LA SÉCURITÉ INTÉRIEURE"))
    pdf.cell(90, 5, clean_txt(f"Tél : {CONFIG['TEL_RESIDENCE']}"), align="R", ln=True)
    pdf.cell(100, 5, clean_txt("DIRECTION DE LA POLICE NATIONALE"), ln=True)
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
def formulaire_enregistrement(cle: str, appartements: list, index_appart: int = 0, avec_scan: bool = False):
    """Formulaire de nouveau client. Une seule version, utilisée par le tableau de bord et la page d'enregistrement."""
    with st.form(f"form_enreg_{cle}", clear_on_submit=True):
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
            dent = st.date_input("Date d'entrée", value=aujourdhui())
            nuits = st.number_input("Nombre de nuits *", min_value=1, step=1)
            if len(appartements) > 1:
                app = st.selectbox("Appartement attribué", appartements, index=index_appart)
            else:
                app = appartements[0]
                st.text_input("Appartement attribué", value=app, disabled=True)
            st.caption(f"Tarif : {fmt_f(CONFIG['PRIX_NUITEE'])} / nuit")

        st.markdown("###### 💳 Paiement & suivi")
        c4, c5, c6 = st.columns(3)
        with c4:
            statut_paiement = st.selectbox("Statut du paiement", ["Non Payé", "Payé"])
            mode_paiement = st.selectbox("Mode de règlement", MODES_PAIEMENT)
        with c5:
            enom = st.text_input("Employé responsable", value=st.session_state.get("user_name", ""))
            etel = st.text_input("Téléphone de l'employé")
        with c6:
            dnom = st.text_input("Démarcheur (optionnel)", help=f"Commission de {int(CONFIG['TAUX_COMMISSION'] * 100)} % si renseigné")
            dtel = st.text_input("Téléphone du démarcheur")
        rais_s = st.text_area("Raison du séjour", height=70)

        scan_img = None
        if avec_scan:
            st.markdown("###### 📸 Pièce d'identité (photo ou scan)")
            s1, s2 = st.columns(2)
            scan_cam = s1.camera_input("Prendre la pièce en photo")
            scan_file = s2.file_uploader("Ou importer une photo (JPG, PNG)", type=["png", "jpg", "jpeg"], key=f"scan_{cle}")
            scan_img = scan_cam or scan_file

        valider = st.form_submit_button("VALIDER L'ENREGISTREMENT ✅", use_container_width=True, type="primary")

    if not valider:
        return
    if not nom.strip() or not tel.strip() or not pnum.strip():
        st.warning("Veuillez remplir les champs obligatoires (*).")
        return

    # Vérifie qu'aucun séjour en cours ne chevauche ces dates dans cet appartement
    dsor = dent + timedelta(days=int(nuits))
    df_s = charger("sejours")
    if not df_s.empty and {"Appartement", "Statut"}.issubset(df_s.columns):
        for _, r in df_s[(df_s["Appartement"] == app) & (df_s["Statut"] == "En cours")].iterrows():
            e, s = parse_date(r.get("Date_Entree")), parse_date(r.get("Date_Sortie"))
            if e and s and dent < s and dsor > e:
                st.error(f"⛔ {app} est déjà réservé pour {r.get('Client_Nom', '')} du {e:%d/%m/%Y} au {s:%d/%m/%Y}.")
                return

    total = int(nuits) * CONFIG["PRIX_NUITEE"]
    comm = total * CONFIG["TAUX_COMMISSION"] if dnom.strip() else 0
    nouvel_id = f"VIP-{uuid.uuid4().hex[:6].upper()}"

    piece_path = ""
    if scan_img is not None:
        piece_path = os.path.join(ID_SCANS_DIR, f"{nouvel_id}_scan.jpg")
        try:
            with open(piece_path, "wb") as f_out:
                f_out.write(scan_img.getbuffer())
        except Exception:
            piece_path = ""

    data = {
        "id": nouvel_id, "Client_Nom": nom.strip(), "Date_Naissance": str(dnais), "Provenance": prov,
        "Piece_Type": piece, "Piece_Num": pnum.strip(), "Tel_Client": f"{indicatif}{tel}".replace(" ", ""),
        "Date_Entree": str(dent), "Date_Sortie": str(dsor), "Raison": rais_s, "Appartement": app,
        "Employe_Nom": enom, "Employe_Tel": etel,
        "Demarcheur_Nom": dnom.strip() or "Aucun", "Demarcheur_Tel": dtel.strip() or "Aucun",
        "Montant_Total": total, "Commission": comm, "Mois": dent.strftime("%m-%Y"), "Statut": "En cours",
        "Paiement": statut_paiement, "Mode_Paiement": mode_paiement, "Piece_Scan_Path": piece_path,
    }
    if sauver(data, "sejours"):
        notifier_nouvelle_occupation(app, nom.strip(), enom, f"{dent:%d/%m/%Y}", f"{dsor:%d/%m/%Y}")
        st.session_state.appart_cible = None
        st.success(f"✅ Séjour enregistré : {nom.strip()} – {app} – {fmt_f(total)}")
        pause_et_relancer(1.2)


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
                                        value=int(num(row.get("Montant_Total"), nuits_val * CONFIG["PRIX_NUITEE"])),
                                        help="Pensez à ajuster le montant si vous changez le nombre de nuits.")
            e_paiement = st.selectbox("Statut du paiement", ["Non Payé", "Payé"], index=1 if est_paye(row.get("Paiement")) else 0)
            m_act = str(row.get("Mode_Paiement", "Espèces"))
            e_mode_p = st.selectbox("Mode de règlement", MODES_PAIEMENT, index=MODES_PAIEMENT.index(m_act) if m_act in MODES_PAIEMENT else 0)
            e_statut = None
            if avec_statut:
                e_statut = st.selectbox("Statut du séjour", ["En cours", "Terminé"],
                                        index=1 if str(row.get("Statut", "")).lower() == "terminé" else 0)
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
    div.card h3 { margin: 0 0 8px 0; font-size: 21px; font-weight: 700; text-shadow: 1px 1px 2px rgba(0,0,0,.2); }
    div.card p { margin: 0; font-size: 15px; font-weight: 600; text-transform: uppercase; }
    div.card small { opacity: .95; font-size: 13px; display: block; margin-top: 6px; line-height: 1.4; }
    span.badge { display: inline-block; margin-top: 8px; padding: 2px 8px; border-radius: 6px; color: white;
                 font-size: 12px; font-weight: bold; }
    div[data-testid="stMetric"] { background: rgba(127,140,141,0.08); border-radius: 12px; padding: 10px 14px; }
</style>
""", unsafe_allow_html=True)


# =====================================================================
# AUTHENTIFICATION (cookie signé : impossible de se donner le rôle admin en modifiant le cookie)
# =====================================================================
def signer(valeur: str) -> str:
    return hmac.new(COOKIE_SECRET.encode(), valeur.encode(), hashlib.sha256).hexdigest()[:32]


def cookie_role_valide(contenu) -> str:
    try:
        role, sig = str(contenu).split("|", 1)
        if role in ("admin", "employe") and hmac.compare_digest(sig, signer(role)):
            return role
    except Exception:
        pass
    return None


cookie_manager = stx.CookieManager(key="cookie_manager")

for cle_init, val_init in (("auth", False), ("role", None), ("user_name", ""),
                           ("page_active", PAGES[0]), ("appart_cible", None),
                           ("selected_app", None), ("editing_search_id", None)):
    if cle_init not in st.session_state:
        st.session_state[cle_init] = val_init

if not st.session_state.auth:
    role_cookie = cookie_role_valide(cookie_manager.get(cookie="auth_role"))
    if role_cookie:
        st.session_state.auth, st.session_state.role = True, role_cookie

if not st.session_state.user_name:
    nom_cookie = cookie_manager.get(cookie="auth_user_name")
    if nom_cookie:
        st.session_state.user_name = str(nom_cookie)

expiration = datetime.now() + timedelta(days=30)

if not st.session_state.auth:
    st.title("🔐 Résidence PARADISO")
    st.markdown("Veuillez entrer vos identifiants pour accéder à l'interface de gestion.")
    col_login, _ = st.columns([1, 2])
    with col_login:
        with st.form("login_form"):
            u = st.text_input("Identifiant")
            p = st.text_input("Mot de passe", type="password")
            if st.form_submit_button("Se connecter 🚀", use_container_width=True, type="primary"):
                compte = COMPTES.get(u.strip())
                if compte and hmac.compare_digest(p, compte["mdp"]):
                    st.session_state.auth, st.session_state.role = True, compte["role"]
                    cookie_manager.set("auth_role", f"{compte['role']}|{signer(compte['role'])}", expires_at=expiration, key="set_role")
                    time_mod.sleep(0.5)
                    st.rerun()
                else:
                    st.error("❌ Identifiants incorrects. Accès refusé.")
    st.stop()

if not st.session_state.user_name.strip():
    st.title("👤 Configuration de votre session")
    st.markdown("Saisissez votre nom et prénom. Ils seront associés aux fiches clients que vous enregistrerez.")
    col_nom, _ = st.columns([1.2, 2])
    with col_nom:
        with st.form("username_form"):
            nom_utilisateur = st.text_input("Nom & prénom de l'utilisateur *")
            if st.form_submit_button("Valider et accéder à l'application 🚀", use_container_width=True, type="primary"):
                if not nom_utilisateur.strip():
                    st.error("Veuillez saisir votre nom.")
                else:
                    st.session_state.user_name = nom_utilisateur.strip()
                    cookie_manager.set("auth_user_name", nom_utilisateur.strip(), expires_at=expiration, key="set_name")
                    time_mod.sleep(0.5)
                    st.rerun()
    st.stop()


# =====================================================================
# APPLICATION (utilisateur connecté)
# =====================================================================
est_admin = st.session_state.role == "admin"
bloques, occupes = obtenir_etats()
now_bf = maintenant()

# ---------- Barre latérale ----------
st.sidebar.image("https://img.icons8.com/color/96/city-buildings.png", width=64)
st.sidebar.markdown(f"### Résidence PARADISO\n👤 **{st.session_state.user_name}**  \nRôle : `{st.session_state.role.upper()}`")
st.sidebar.info(f"📍 Ouagadougou : {now_bf:%d/%m/%Y – %H:%M}")

_nb_att = nb_en_attente()
if _nb_att > 0:
    st.sidebar.warning(f"📴 {_nb_att} modification(s) en attente de synchronisation.")
    if st.sidebar.button("🔄 Synchroniser maintenant", use_container_width=True):
        reste = rejouer_file_attente()
        st.cache_data.clear()
        st.toast("Synchronisation terminée." if reste == 0 else f"Toujours hors ligne ({reste} en attente).",
                 icon="✅" if reste == 0 else "⚠️")
        st.rerun()

pages_visibles = PAGES if est_admin else [p for p in PAGES if p not in ("⚙️ ADMINISTRATION", "📈 RAPPORT PDF")]
if st.session_state.page_active not in pages_visibles:
    st.session_state.page_active = pages_visibles[0]


def sync_menu():
    st.session_state.page_active = st.session_state._menu_radio


st.sidebar.radio("Navigation", pages_visibles, index=pages_visibles.index(st.session_state.page_active),
                 key="_menu_radio", on_change=sync_menu)

if st.sidebar.button("Se déconnecter 🚪", use_container_width=True):
    for nom_cookie_a_suppr, k in (("auth_role", "del_role"), ("auth_user_name", "del_name")):
        try:
            cookie_manager.delete(nom_cookie_a_suppr, key=k)
        except Exception:
            pass
    st.session_state.auth, st.session_state.role, st.session_state.user_name = False, None, ""
    st.session_state.page_active = PAGES[0]
    time_mod.sleep(0.5)
    st.rerun()

# ---------- Bandeau : dernière occupation (moins de 24 h) ----------
_notifs = _lire_json(NOTIFICATION_OCCUPATION_FILE)
if _notifs:
    n0 = _notifs[0]
    try:
        recente = (now_bf - CONFIG["TZ_BF"].localize(datetime.strptime(n0["timestamp"], "%d/%m/%Y %H:%M"))) < timedelta(hours=24)
    except Exception:
        recente = False
    if recente:
        st.info(f"📢 **{n0['timestamp']}** : **{n0['appart']}** marqué **OCCUPÉ** par **{n0['employe']}** "
                f"(client : **{n0['client']}**, du {n0['de']} au {n0['ds']}).")

# ---------- Alerte check-out (à partir de 10h55) ----------
user_curr = st.session_state.user_name.strip().lower()
alertes = []
for app_name, info in occupes.items():
    bientot = info["retard"] or (info["depart_aujourdhui"] and now_bf.time() >= time(10, 55))
    emp = info["employe_nom"].strip().lower()
    concerne = est_admin or not emp or emp == user_curr or user_curr in emp or emp in user_curr
    if bientot and concerne:
        alertes.append((app_name, info))

if alertes:
    for app_name, info in alertes:
        st.error(f"🔔 **CHECK-OUT** : le séjour de **{info['client']}** ({app_name}) expire le **{info['fin']}**. "
                 "Mettez fin au séjour ou prolongez-le.")
    st.components.v1.html("""
    <script>
    (function () {
        try {
            var ctx = new (window.AudioContext || window.webkitAudioContext)();
            var bip = function (delai, freq) {
                setTimeout(function () {
                    if (ctx.state === 'suspended') { ctx.resume(); }
                    var o = ctx.createOscillator(), g = ctx.createGain();
                    o.type = 'sine'; o.frequency.setValueAtTime(freq, ctx.currentTime);
                    g.gain.setValueAtTime(0.5, ctx.currentTime);
                    g.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + 0.5);
                    o.connect(g); g.connect(ctx.destination); o.start(); o.stop(ctx.currentTime + 0.5);
                }, delai);
            };
            [0, 1500, 3000, 4500, 6000, 7500, 9000].forEach(function (d) { bip(d, 880); bip(d + 250, 1174.66); });
        } catch (e) { console.log("Erreur audio :", e); }
        // Recharge la PAGE (et pas seulement ce cadre invisible) chaque minute pour rejouer l'alerte
        setTimeout(function () { try { window.parent.location.reload(); } catch (e) { window.location.reload(); } }, 60000);
    })();
    </script>
    """, height=0)


# =====================================================================
# 1. TABLEAU DE BORD
# =====================================================================
def carte_appartement(app: str) -> str:
    if app in bloques:
        return (f"<div class='card card-maintenance'><h3>{esc(app)}</h3><p>❌ Maintenance</p>"
                f"<small>{esc(bloques[app])}</small></div>")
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
                f"<small>{esc(info['client'])}<br>{detail}</small>{badge}</div>")
    return f"<div class='card card-libre'><h3>{esc(app)}</h3><p>🟢 Libre</p><small>Prêt à accueillir</small></div>"


if st.session_state.page_active == "🏠 Tableau de bord":
    st.header("🏢 Cockpit de gestion – Résidence PARADISO")

    # Indicateurs rapides
    nb_total = len(CONFIG["APPARTEMENTS"])
    nb_occ = sum(1 for a in CONFIG["APPARTEMENTS"] if a in occupes)
    nb_maint = sum(1 for a in CONFIG["APPARTEMENTS"] if a in bloques and a not in occupes)
    nb_impayes = sum(1 for i in occupes.values() if not est_paye(i["paiement"]))
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Taux d'occupation", f"{nb_occ / nb_total:.0%}", f"{nb_occ}/{nb_total} occupés", delta_color="off")
    k2.metric("Appartements libres", nb_total - nb_occ - nb_maint)
    k3.metric("En maintenance", nb_maint)
    k4.metric("Séjours non payés", nb_impayes, delta_color="off")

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

    selected_app = st.session_state.selected_app
    st.markdown(f"### ⚙️ Contrôle : **{selected_app}**")

    # --- Appartement en maintenance ---
    if selected_app in bloques:
        st.warning(f"Appartement bloqué pour maintenance. Motif : **{bloques[selected_app]}**")
        c_m1, c_m2 = st.columns(2)
        with c_m1:
            if st.button("🟢 Rendre disponible (fin de maintenance)", key=f"m_dispo_{selected_app}",
                         use_container_width=True, type="primary"):
                actualiser_maintenance(selected_app, "Disponible (Fin de maintenance)", "")
                st.success(f"{selected_app} est de nouveau disponible.")
                pause_et_relancer()
        with c_m2:
            new_reason = st.text_input("Modifier le motif :", value=bloques[selected_app], key=f"m_reason_{selected_app}")
            if st.button("Sauvegarder le motif", key=f"m_save_{selected_app}", use_container_width=True):
                actualiser_maintenance(selected_app, "Inaccessible", new_reason)
                st.success("Motif mis à jour.")
                pause_et_relancer()

    # --- Appartement occupé ---
    elif selected_app in occupes:
        info = occupes[selected_app]
        paye = est_paye(info["paiement"])
        if info["retard"]:
            st.error("🚨 **RETARD DE LIBÉRATION (passé 11h00)** : faites le check-out ou prolongez le séjour.")
        elif info["depart_aujourdhui"]:
            st.warning("⏰ **Départ prévu aujourd'hui à 11h00** : vérifiez le départ ou la prolongation.")

        c_info, c_actions = st.columns([1.5, 1])
        with c_info:
            st.markdown(f"""
| | |
|:--|:--|
| **Client** | {info['client']} |
| **Téléphone** | {info['tel']} |
| **Entrée** | {info['debut']} |
| **Libération prévue** | {info['fin']} |
| **Montant total** | {fmt_f(info['montant'])} |
| **Paiement** | {'🟢 Payé' if paye else '🔴 Non payé'} ({info['mode_paiement']}) |
| **Employé** | {info['employe_nom'] or '—'} |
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
                    patch_sejour(info["id_sej"], {"Paiement": "Payé", "Mode_Paiement": mode_enc})
                    st.success("✅ Paiement validé !")
                    pause_et_relancer()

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
                                st.success("Dépense enregistrée !")
                                pause_et_relancer()
                        else:
                            st.warning("Veuillez saisir le motif.")

            st.write("")
            confirmer = st.checkbox("Je confirme le départ du client", key=f"conf_out_{selected_app}")
            if not paye:
                st.caption("⚠️ Séjour non payé : validez le paiement avant le check-out si le client a réglé.")
            if st.button("🏁 Mettre fin au séjour (check-out)", key=f"fin_{selected_app}",
                         use_container_width=True, disabled=not confirmer):
                patch_sejour(info["id_sej"], {"Statut": "Terminé", "Date_Sortie": str(aujourdhui())})
                st.success(f"Séjour terminé pour {selected_app}.")
                pause_et_relancer()

    # --- Appartement libre ---
    else:
        st.success(f"L'appartement **{selected_app}** est libre.")
        tab_reg, tab_maint = st.tabs(["📝 Enregistrer un client", "🔧 Mettre en maintenance"])
        with tab_reg:
            formulaire_enregistrement(f"dash_{selected_app}", [selected_app])
        with tab_maint:
            with st.form(f"maint_form_{selected_app}"):
                rais_m = st.text_area("Observations / motif du blocage", height=110, placeholder="Ex : panne de climatisation…")
                if st.form_submit_button("Bloquer pour maintenance 🛠️", use_container_width=True):
                    actualiser_maintenance(selected_app, "Inaccessible", rais_m or "Maintenance technique")
                    st.success(f"{selected_app} bloqué pour maintenance.")
                    pause_et_relancer()


# =====================================================================
# 2. ENREGISTREMENT CLIENT
# =====================================================================
elif st.session_state.page_active == "📝 Enregistrement Client":
    st.header("📝 Nouvelle fiche client")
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
        filtre_statut = f2.selectbox("Statut", ["Tous", "En cours", "Terminé"])
        filtre_paiement = f3.selectbox("Paiement", ["Tous", "Payé", "Non Payé"])

        df_filtered = filtrer_recherche(df_sejours, search_query)
        if filtre_statut != "Tous" and "Statut" in df_filtered.columns:
            df_filtered = df_filtered[df_filtered["Statut"] == filtre_statut]
        if filtre_paiement != "Tous" and "Paiement" in df_filtered.columns:
            masque_p = df_filtered["Paiement"].apply(est_paye).astype(bool)
            df_filtered = df_filtered[masque_p if filtre_paiement == "Payé" else ~masque_p]

        st.caption(f"{len(df_filtered)} séjour(s) affiché(s)")

        with st.expander("🚓 Registre de police officiel (pour les autorités)", expanded=False):
            st.markdown("Registre des clients de la liste ci-dessus, à transmettre à la Police nationale.")
            p1, p2 = st.columns(2)
            p1.download_button("📄 Registre de police (PDF)",
                               data=generer_registre_police_pdf(df_filtered, "GLOBAL"),
                               file_name=f"Registre_Police_Paradiso_{now_bf:%Y%m%d}.pdf",
                               mime="application/pdf", type="primary", use_container_width=True)
            cols_police = ["Client_Nom", "Date_Naissance", "Provenance", "Piece_Type", "Piece_Num", "Tel_Client",
                           "Date_Entree", "Date_Sortie", "Appartement", "Raison", "Employe_Nom"]
            p2.download_button("📊 Registre de police (CSV Excel)",
                               data=df_filtered[[c for c in cols_police if c in df_filtered.columns]].to_csv(index=False, encoding="utf-8-sig"),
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
            d4.metric("Statut", str(selected_row.get("Statut", "")))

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
                        "Statut": ["En cours", "Terminé"] if onglet == "sejours" else ["Inaccessible", "Disponible (Fin de maintenance)"],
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
                        if onglet == "sejours":
                            d_e, d_s = parse_date(nouvelles.get("Date_Entree")), parse_date(nouvelles.get("Date_Sortie"))
                            if d_e and d_s and d_s <= d_e:
                                st.error("⛔ La date de sortie doit être après la date d'entrée.")
                                st.stop()
                        # On n'envoie que les champs réellement modifiés
                        changes = {k: v for k, v in nouvelles.items()
                                   if str(v) != str(ligne_sel.get(k, "")) and not (k in CHAMPS_NUM and num(v) == num(ligne_sel.get(k)))}
                        changes = {k: (int(v) if k in CHAMPS_NUM and float(v).is_integer() else v) for k, v in changes.items()}
                        if not changes:
                            st.info("Aucune modification détectée.")
                        elif patch_ligne(onglet, id_col, sel, changes):
                            st.success(f"✅ Ligne modifiée : {', '.join(changes)}")
                            pause_et_relancer(1.2)

                with tab_sup:
                    st.warning(f"Suppression définitive de : **{libelle_ligne(sel)}**")
                    ok = st.checkbox("Je confirme la suppression définitive", key=f"conf_sup_{onglet}_{sel}")
                    if st.button("SUPPRIMER 🗑️", type="primary", disabled=not ok):
                        if supprimer_ligne(onglet, id_col, sel):
                            st.toast("Ligne supprimée.", icon="✅")
                            st.cache_data.clear()
                            st.rerun()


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
                peut_supprimer = est_admin or (auteur and auteur == st.session_state.user_name)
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
