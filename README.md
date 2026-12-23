# Analyse technique quotidienne

Chaque soir de semaine, GitHub Actions télécharge les cours (Yahoo Finance via
yfinance), calcule les indicateurs (pandas-ta) et enregistre les résultats dans
le dossier `data/`. Les tâches planifiées Claude lisent ces fichiers.

## Horaires (heure de Paris)
- Après la clôture européenne : 17h50 (sans le scan large)
- Après la clôture américaine : 22h20 (avec le scan large S&P 500 + Nasdaq 100)

Ces lancements viennent de deux tâches planifiées Claude (lundi au vendredi) qui
déclenchent le workflow en mode `auto`. Les crons GitHub du workflow restent en
secours, mais GitHub les retarde souvent de plusieurs heures.

## Alertes de cours (push)
`alertes.yml` surveille les niveaux de `alertes.json` toutes les 10 minutes, de 8h55 à
22h05 (Paris), et envoie une notification via [ntfy](https://ntfy.sh). Le sujet ntfy est
dans le secret GitHub `NTFY_TOPIC` (Settings → Secrets and variables → Actions).
`alertes.json` est mis à jour chaque soir par une tâche planifiée Claude (`app_sync.py`) :
il ne contient que des niveaux de cours, jamais de quantités ni de montants.

## Fichiers produits (`data/`)
| Fichier | Contenu |
|---|---|
| `statut.json` | Heure d'exécution, tickers en échec, date de dernière séance par ticker, signaux d'achat |
| `synthese.csv` / `synthese.json` | Une ligne par ticker : cours, OHLC, volume vs moyenne 20 j, EMA 20/50/100/200, SMA 50/200, RSI, MACD (et valeurs de la veille), ATR, tendance, signal pullback |
| `historique.csv` | Les 260 dernières séances de chaque ticker avec tous les indicateurs |

## Modifier la liste des titres
Éditez `tickers.txt` directement sur GitHub (icône crayon), puis « Commit changes ».
Les sections `[PEA]`, `[WATCHLIST]`, `[CTO]`, `[INDICES]` servent à regrouper les titres.

## Lancer à la main
Onglet **Actions** → **Analyse technique quotidienne** → **Run workflow**
(mode `forcer` par défaut : tout est lancé, scan large compris, quelle que soit l'heure).

## Signal d'achat (pullback EMA20, achat uniquement)
Tendance haussière (cours et EMA50 > EMA200) + plus bas récent au contact de l'EMA20
avec clôture au-dessus + RSI entre 40 et 60 en hausse + histogramme MACD en hausse.
Les paramètres sont en tête de `analyse_technique.py`.

Aide à la décision uniquement, pas un conseil en investissement.
