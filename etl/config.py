"""Paramètres de l'ETL SmartGrid (surchargeables par variables d'environnement)."""
import os
from datetime import date
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
DIR_CSV = RACINE / "data" / "csv"
DIR_QUALITE = RACINE / "rapport" / "qualite"

PG = dict(
    host=os.getenv("PG_HOST", "localhost"),
    port=int(os.getenv("PG_PORT", "5434")),
    dbname=os.getenv("PG_DB", "smartgrid"),
    user=os.getenv("PG_USER", "smartgrid"),
    password=os.getenv("PG_PASSWORD", "smartgrid"),
)
CASSANDRA_HOSTS = os.getenv("CASSANDRA_HOSTS", "127.0.0.1").split(",")
CASSANDRA_PORT = int(os.getenv("CASSANDRA_PORT", "9042"))
KEYSPACE = "smartgrid"

# Fenêtre des données disponibles dans la source opérationnelle
DATE_DEBUT_SOURCE = date(2025, 1, 1)
DATE_FIN_SOURCE = date(2025, 12, 31)

# Règles de qualité / transformation
HEURES_PLEINES = range(6, 22)          # HP 06:00-21:59 (identique à dw.dim_temps)
MAX_TROU_INTERPOLATION = 12            # 12 demi-heures = 6 h max interpolées
FACTEUR_PIC_P95 = 10                   # pic aberrant si kwh > 10 x P95 du compteur (mois)
PIC_MIN_KWH = 1.0                      # ... et > 1 kWh (évite les faux positifs à bas niveau)
CONCURRENCE_CASSANDRA = 100

SEUILS = {                             # (vert, orange) -> au-delà : rouge
    "taux_manquants": (0.02, 0.05),
    "taux_aberrantes": (0.001, 0.005),
    "ecart_kwh": (0.0001, 0.001),
}
