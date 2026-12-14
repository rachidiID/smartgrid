# ============================================================================
# SmartGrid Analytics - Restauration automatique de l'entrepôt sous Windows
# ----------------------------------------------------------------------------
# But : créer un serveur PostgreSQL réservé au projet, y restaurer
#       smartgrid_dw.dump (schémas dw et mart) puis contrôler le résultat,
#       afin que Power BI Desktop puisse s'y connecter.
#
# Choix justifiés :
#   * PostgreSQL 18 natif plutôt que Docker : ce PC a 8 Go de RAM, et Docker
#     ajoute une machine virtuelle complète. pg_restore 18 sait lire une
#     sauvegarde produite par PostgreSQL 15.
#   * Serveur séparé de celui déjà installé (autre dossier, autre port) : on ne
#     modifie rien à l'installation existante et son mot de passe est inutile.
#   * Port 5434, base et utilisateur "smartgrid" : mêmes valeurs que le README
#     et docker-compose.yml, donc une seule configuration à documenter.
#     (Ne pas lancer en même temps le PostgreSQL Docker, qui prend ce port.)
#   * Données hors de OneDrive : la synchronisation d'une base en cours
#     d'écriture peut la corrompre.
#   * Écoute sur localhost uniquement : la base n'est pas visible sur le réseau.
#
# Usage :   .\powerbi\restaurer_entrepot.ps1            (créer, démarrer, restaurer)
#           .\powerbi\restaurer_entrepot.ps1 -Arreter   (arrêter le serveur)
# Le script peut être relancé sans risque : chaque étape déjà faite est sautée.
# ============================================================================
param([switch]$Arreter)

# Toute erreur PowerShell arrête le script (les .exe sont testés via $LASTEXITCODE)
$ErrorActionPreference = 'Stop'

# --- Paramètres --------------------------------------------------------------
$bin    = 'C:\Program Files\PostgreSQL\18\bin'          # outils PostgreSQL (hors PATH)
$racine = Split-Path -Parent $PSScriptRoot              # dossier du dépôt
$dump   = Join-Path $racine 'smartgrid_dw.dump'         # sauvegarde fournie (ignorée par git)
$donnees = Join-Path $HOME 'smartgrid_pg'               # fichiers du serveur du projet
$journal = Join-Path $donnees 'serveur.log'             # journal du serveur
$port = 5434
$env:PGPASSWORD = 'smartgrid'                           # mot de passe de démonstration du projet

# Arrêt demandé : "fast" ferme les connexions et écrit proprement sur le disque
if ($Arreter) {
    & "$bin\pg_ctl.exe" stop -D $donnees -m fast
    return
}

# Petite fonction : exécuter une requête sur une base et renvoyer le résultat brut
function Invoke-Sql([string]$base, [string]$requete) {
    $resultat = & "$bin\psql.exe" -h localhost -p $port -U smartgrid -d $base -X -A -t -v ON_ERROR_STOP=1 -c $requete
    if ($LASTEXITCODE -ne 0) { throw "Echec de la requête : $requete" }
    return $resultat
}

# --- 1. Créer le serveur (une seule fois) ------------------------------------
if (-not (Test-Path (Join-Path $donnees 'PG_VERSION'))) {
    Write-Host '1/4  Création du serveur PostgreSQL du projet...'
    $motDePasse = New-TemporaryFile                     # initdb lit le mot de passe dans un fichier
    Set-Content -Path $motDePasse -Value $env:PGPASSWORD -Encoding Ascii
    # -E UTF8 : accents ; ICU fr-FR : tri alphabétique français correct ;
    # --locale=C : messages en anglais, lisibles quel que soit l'encodage de la console ;
    # scram-sha-256 : authentification par mot de passe recommandée par PostgreSQL
    & "$bin\initdb.exe" -D $donnees -U smartgrid -E UTF8 --locale=C `
        --locale-provider=icu --icu-locale=fr-FR `
        --auth=scram-sha-256 --pwfile=$motDePasse
    $code = $LASTEXITCODE
    Remove-Item $motDePasse                             # le fichier temporaire ne reste pas
    if ($code -ne 0) { throw 'initdb a échoué' }

    # Réglages repris de docker-compose.yml (dimensionnés pour 8 Go de RAM)
    Add-Content -Path (Join-Path $donnees 'postgresql.conf') -Encoding Ascii -Value @"

# --- SmartGrid ---
listen_addresses = 'localhost'
port = $port
shared_buffers = 256MB
work_mem = 32MB
maintenance_work_mem = 256MB
max_wal_size = 1GB
max_parallel_workers_per_gather = 2
"@
}

# --- 2. Démarrer le serveur ---------------------------------------------------
& "$bin\pg_isready.exe" -h localhost -p $port -q
if ($LASTEXITCODE -ne 0) {
    Write-Host '2/4  Démarrage du serveur...'
    # Lancé dans un processus caché pour que le serveur survive à la fenêtre courante
    Start-Process -FilePath "$bin\pg_ctl.exe" -WindowStyle Hidden `
        -ArgumentList "start -D `"$donnees`" -l `"$journal`""
    foreach ($essai in 1..30) {                         # attendre au plus 60 secondes
        Start-Sleep -Seconds 2
        & "$bin\pg_isready.exe" -h localhost -p $port -q
        if ($LASTEXITCODE -eq 0) { break }
    }
    if ($LASTEXITCODE -ne 0) { throw "Le serveur ne répond pas, voir $journal" }
}

# --- 3. Créer la base et restaurer la sauvegarde -----------------------------
if (-not (Invoke-Sql 'postgres' "SELECT 1 FROM pg_database WHERE datname = 'smartgrid'")) {
    & "$bin\createdb.exe" -h localhost -p $port -U smartgrid smartgrid
    if ($LASTEXITCODE -ne 0) { throw 'createdb a échoué' }
}
if ((Invoke-Sql 'smartgrid' "SELECT to_regclass('dw.fait_consommation') IS NULL") -eq 't') {
    if (-not (Test-Path $dump)) { throw "Sauvegarde introuvable : $dump" }
    Write-Host '3/4  Restauration (quelques minutes)...'
    # --single-transaction : tout est restauré, ou rien ; jamais de base à moitié remplie
    & "$bin\pg_restore.exe" -h localhost -p $port -U smartgrid -d smartgrid --single-transaction $dump
    if ($LASTEXITCODE -ne 0) { throw 'pg_restore a échoué' }
    Invoke-Sql 'smartgrid' 'ANALYZE' | Out-Null          # statistiques pour l'optimiseur
}

# Couche lue par Power BI (schéma pbi) : recréée à chaque lancement, sans toucher aux données
$env:PGCLIENTENCODING = 'UTF8'                           # le fichier SQL contient des accents
& "$bin\psql.exe" -h localhost -p $port -U smartgrid -d smartgrid -X -q -v ON_ERROR_STOP=1 `
    -c 'SET client_min_messages = warning' -f (Join-Path $racine 'sql\dw\05_powerbi.sql')
if ($LASTEXITCODE -ne 0) { throw 'La création des vues Power BI a échoué' }

# --- 4. Contrôles ---------------------------------------------------------------
Write-Host '4/4  Contrôles...'
$mesures = Invoke-Sql 'smartgrid' 'SELECT count(*) FROM dw.fait_consommation'
# Le datamart doit porter exactement la même énergie que la table de faits
$ecart = Invoke-Sql 'smartgrid' 'SELECT (SELECT sum(kwh) FROM dw.fait_consommation) - (SELECT sum(kwh) FROM mart.mv_conso_jour_client)'
$jour = Invoke-Sql 'smartgrid' 'SELECT count(*) FROM mart.mv_conso_jour_client'
$vides = Invoke-Sql 'smartgrid' 'SELECT count(*) FROM pg_matviews WHERE NOT ispopulated'

"Mesures dans dw.fait_consommation        : $mesures (attendu 8760000)"
"Lignes de mart.mv_conso_jour_client      : $jour (attendu 182500)"
"Ecart de kWh entre faits et datamart     : $ecart (attendu 0)"
"Vues matérialisées restées vides         : $vides (attendu 0)"
"Incidents dans dw.fait_incidents         : $(Invoke-Sql 'smartgrid' 'SELECT count(*) FROM dw.fait_incidents') (attendu 455)"
"Versions dans dw.dim_compteur (SCD 2)    : $(Invoke-Sql 'smartgrid' 'SELECT count(*) FROM dw.dim_compteur') (attendu 574)"
"Clients dans dw.dim_client               : $(Invoke-Sql 'smartgrid' 'SELECT count(*) FROM dw.dim_client') (attendu 500)"
if ($mesures -ne '8760000' -or [decimal]$ecart -ne 0 -or $vides -ne '0') {
    throw 'Au moins un contrôle est en échec'
}
"OK : connecter Power BI à  localhost:$port , base smartgrid, utilisateur smartgrid."
