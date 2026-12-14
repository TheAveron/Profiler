# Audit du dépôt `Profiler`

*Audit réalisé le 13/12/2026 sur le commit `7010b3b`, avec Python 3.13.*

> **Mise à jour :** les problèmes bloquants B1 à B6 et l'étape 1 du plan d'action (section 3) sont corrigés dans la PR #1, et l'étape 2 dans la PR #2 (paquet renommé `averon-profiler`, import `averon_profiler`). Le reste du rapport décrit l'état initial.

---

## 1. Résumé

Le dépôt fournit un petit module Python (`profiler/profiler.py`, 135 lignes) qui expose **4 décorateurs** de profilage reposant sur la bibliothèque standard (`cProfile`, `pstats`, `tracemalloc`) et sur `matplotlib` :

| Décorateur | Rôle |
|---|---|
| `profile` | Profilage CPU (cProfile) d'une fonction synchrone, affiche les 100 premières lignes triées par temps cumulé |
| `profile_async` | Pareil pour une coroutine (`async def`) |
| `profile_with_memory` | cProfile + mémoire courante et pic via `tracemalloc` |
| `profile_with_memory_graph` | Pareil, avec en plus un thread qui relève la mémoire toutes les 10 ms et l'affiche en graphique matplotlib |

L'idée est bonne et l'implémentation est lisible, mais **en l'état le paquet n'est pas utilisable de façon fiable dans un autre projet**. Les tests ne passent pas, l'installation ne déclare pas ses dépendances, et plusieurs cas d'usage courants (exception, récursion, appels imbriqués, async concurrent) cassent le profileur ou bloquent le programme.

### Problèmes bloquants (vérifiés en exécutant le code)

| # | Problème | Effet |
|---|---|---|
| B1 | `__init__.py` n'exporte pas `profile_with_memory_graph` | `from profiler import profile_with_memory_graph` → `ImportError`. **Toute la suite de tests échoue dès l'import.** |
| B2 | `matplotlib` est importé au chargement du module mais absent de `install_requires` | Après `pip install -e .`, `import profiler` → `ModuleNotFoundError`. Même `@profile` est inutilisable sans matplotlib. |
| B3 | Aucun `try/finally` | Si la fonction profilée lève une exception, le `cProfile.Profile` reste actif. **Tout appel suivant de n'importe quel décorateur échoue** avec `ValueError: tool 2 is already in use` (Python ≥ 3.12). |
| B4 | Récursion / imbrication non gérées | Une fonction récursive décorée, ou une fonction décorée qui en appelle une autre, lève `ValueError: tool 2 is already in use` (un seul profileur actif à la fois depuis Python 3.12). Le profileur externe reste alors activé (voir B3). |
| B5 | `profile_async` avec des appels concurrents | `asyncio.gather(f(), f())` sur une coroutine décorée lève la même `ValueError`. |
| B6 | `profile_with_memory_graph` + exception | Le thread d'échantillonnage n'est jamais arrêté, et c'est un thread non-daemon : **le processus ne se termine plus** (constaté : bloqué jusqu'au timeout). `tracemalloc` reste aussi actif. |

---

## 2. Revue détaillée, point par point

### 2.1 Packaging : `setup.py`, `__init__.py`, `README.md`

**Ce qui est fait**
- Un `setup.py` minimal (`name="profiler_module"`, `version="1.0"`, `find_packages()`).
- `profiler/__init__.py` réexporte 3 des 4 décorateurs.
- Un README de 10 lignes et une licence MIT.

**Problèmes**
1. **Exports incomplets (B1)** : il manque `profile_with_memory_graph`, et il n'y a pas de `__all__`.
2. **Dépendances non déclarées (B2)** : `install_requires=[]` alors que matplotlib est importé au niveau du module.
3. `tests_require=["unittest"]` : `unittest` fait partie de la bibliothèque standard, et `tests_require` est obsolète dans setuptools.
4. `find_packages()` sans exclusion installe aussi `tests/` si on y ajoute un `__init__.py`.
5. Aucun `python_requires`, aucune métadonnée (auteur, description, classifiers).
6. Le nom de distribution (`profiler_module`) diffère du nom importé (`profiler`). Ce dernier est très générique, proche du module standard `profile`, et facilement en collision avec un autre paquet ou un fichier `profiler.py` dans un projet client.
7. Le **README est tronqué** : le bloc de code n'est pas fermé, et il n'y a ni exemple d'utilisation ni description des décorateurs.
8. Le module `profiler/profiler.py` porte le même nom que le paquet (`profiler.profiler`), ce qui prête à confusion.
9. Il n'y a pas de numéro de version accessible (`profiler.__version__`).

**Améliorations proposées**
- Passer à un **`pyproject.toml`** (PEP 621), qui est le standard actuel :
  ```toml
  [project]
  name = "averon-profiler"          # nom unique
  version = "0.2.0"
  requires-python = ">=3.9"
  dependencies = []
  [project.optional-dependencies]
  plot = ["matplotlib>=3.5"]
  dev  = ["pytest", "pytest-asyncio"]
  ```
  matplotlib devient une dépendance **optionnelle** (`pip install averon-profiler[plot]`).
- Dans `__init__.py`, exporter les 4 décorateurs et définir `__all__` et `__version__`.
- Adopter une structure `src/` (`src/averon_profiler/...`). Elle évite que les tests passent « par accident » grâce au répertoire courant au lieu du paquet installé.
- Compléter le README : installation (y compris depuis Git : `pip install git+https://github.com/TheAveron/Profiler`), un exemple par décorateur, un exemple de sortie et les limitations connues.

---

### 2.2 Structure commune des décorateurs

**Ce qui est fait** : les 4 décorateurs dupliquent la même séquence (créer `cProfile.Profile`, `enable`, appeler, `disable`, formater avec `pstats`, `print`).

**Problèmes**
1. **Pas de `functools.wraps`** : la fonction décorée perd son nom, sa docstring, sa signature et ses annotations (vérifié : `fact.__name__ == "inner"`, `__doc__ is None`). Cela gêne le débogage, l'introspection, les frameworks qui lisent la signature (FastAPI, Click, pytest…) et les autres décorateurs.
2. **Pas de `try/finally` (B3, B6)** : en cas d'exception, `pr.disable()`, `tracemalloc.stop()` et `stop_event.set()` ne sont jamais appelés, et le rapport n'est pas affiché alors que c'est souvent le moment où on en a le plus besoin.
3. **Duplication** : environ 80 % du code est copié-collé 4 fois. Les variantes ont d'ailleurs déjà divergé : `print_stats(100)` dans `profile` mais `print_stats()` (tout afficher) ailleurs.
4. **Aucun paramétrage** : clé de tri, nombre de lignes, destination de la sortie, fichier `.prof`, activation conditionnelle… rien n'est configurable.
5. **Sortie via `print`** : elle pollue stdout (gênant pour un CLI dont la sortie est consommée ailleurs) et ne peut être ni redirigée vers `logging` ni désactivée.
6. **Pas de désactivation globale** : on ne peut pas laisser les décorateurs dans le code et les neutraliser en production (variable d'environnement, flag).
7. **Profilage de toute la pile** : le rapport `pstats` complet contient des centaines de lignes de bibliothèque standard ou internes, ce qui noie l'information utile.

**Améliorations proposées**
- Un **cœur unique** sous forme de *context manager*, que les décorateurs réutilisent :
  ```python
  @contextmanager
  def profiled(name, *, sort="cumulative", limit=30, memory=False,
               output=None, dump=None):
      pr = cProfile.Profile()
      started_tm = memory and not tracemalloc.is_tracing()
      if started_tm:
          tracemalloc.start()
      pr.enable()
      try:
          yield
      finally:
          pr.disable()
          ...  # stats + mémoire, puis stop si on l'a démarré
          _report(...)
  ```
  Cela offre en plus `with profiled("bloc"):` pour profiler un morceau de code sans fonction dédiée.
- **Un seul décorateur `profile`** qui détecte lui-même les coroutines (`inspect.iscoroutinefunction`), et accepte les deux syntaxes `@profile` et `@profile(sort="tottime", limit=20, memory=True)`.
- `functools.wraps(fnc)` systématiquement.
- Une sortie configurable : `output=` (stream, `logging.Logger` ou callable), `dump="out.prof"` via `pstats.Stats.dump_stats` pour ouvrir le profil ensuite dans **snakeviz**, **tuna** ou `gprof2dot`.
- Désactivation par variable d'environnement (`PROFILER_DISABLED=1`), auquel cas le décorateur renvoie la fonction **inchangée**, à coût nul.
- Filtrage du rapport (`stats.print_stats(limit)` accepte aussi des regex, par exemple le nom du module client).

---

### 2.3 `profile` (synchrone)

**Ce qui est fait** : cProfile autour d'un appel, tri par temps cumulé, 100 lignes affichées.

**Problèmes spécifiques**
- **Récursion et imbrication impossibles (B4)** : depuis Python 3.12, `cProfile` s'appuie sur `sys.monitoring` et un seul profileur peut être actif. Une fonction récursive décorée plante au deuxième niveau, tout comme une fonction profilée qui appelle une autre fonction profilée.
- Pas de thread-safety : deux threads qui appellent en parallèle une fonction décorée entrent en conflit de la même façon.
- `print_stats(100)` est arbitraire : c'est trop pour une lecture rapide, et non modifiable.

**Améliorations**
- Un **garde de réentrance** : un compteur global (ou `contextvars.ContextVar`) indique si un profilage est déjà en cours. Si c'est le cas, on appelle simplement la fonction sans relancer de profileur ; ses appels apparaissent déjà dans le profil externe.
- Un `threading.Lock` (ou ce même garde) pour qu'un seul profilage soit actif à la fois, avec un avertissement si un autre est refusé.

---

### 2.4 `profile_async`

**Ce qui est fait** : même logique avec `await`.

**Problèmes spécifiques**
- **Concurrence (B5)** : deux exécutions simultanées de la coroutine décorée plantent.
- **Mesure faussée par construction** : cProfile reste actif pendant tous les `await`, donc il mesure aussi **toutes les autres tâches** de la boucle d'événements qui s'exécutent pendant ce temps. Le rapport ne décrit pas la coroutine seule.
- Faute de `wraps`, on perd la signature. Petite faute de frappe aussi : « asyncroneous » au lieu de « asynchronous ».
- On ne peut pas appliquer `@profile` à une coroutine : sans détection, l'utilisateur obtient un profil vide de la création de la coroutine, sans avertissement.

**Améliorations**
- Fusionner avec `profile` grâce à la détection automatique (voir 2.2).
- Documenter clairement la limite « mesure la boucle entière », ou proposer une alternative adaptée à l'asynchrone : **[pyinstrument](https://pyinstrument.readthedocs.io/)** (profileur statistique qui gère correctement async), ou une simple mesure du temps réel écoulé (`time.perf_counter`) par coroutine.
- Pour le temps réel, ajouter un décorateur léger `@timed` qui ne mesure que la durée. C'est souvent ce qu'on veut vraiment en async, et son coût est quasi nul.

---

### 2.5 `profile_with_memory`

**Ce qui est fait** : `tracemalloc.start()` et cProfile, puis affichage de la mémoire « courante » et du pic en KB.

**Problèmes spécifiques**
1. **Imbrication** : une fonction décorée qui en appelle une autre plante (B4). Même sans cProfile, le `tracemalloc.stop()` de la fonction interne **arrêterait le traçage de la fonction externe** et réinitialiserait ses compteurs.
2. Si `tracemalloc` était déjà actif (lancé par l'utilisateur ou `PYTHONTRACEMALLOC`), le décorateur l'arrête quand même à la fin.
3. **Mesures croisées** : `tracemalloc` ralentit fortement l'exécution (mesuré : **×14** sur une boucle de création de chaînes), et cProfile ajoute son propre surcoût. Les temps affichés sont donc très pessimistes, et les allocations de cProfile lui-même sont comptées dans la mémoire.
4. **Sens de la valeur « current »** : c'est la mémoire encore allouée à la fin, ce qui inclut la valeur de retour et les fuites éventuelles. C'est utile, mais ce n'est pas documenté. Le **pic** est l'information la plus intéressante.
5. `tracemalloc` ne voit que les allocations faites via l'allocateur Python. La mémoire allouée par des extensions C comme NumPy est en partie invisible, et le RSS du processus n'est pas mesuré.
6. Il n'y a **aucune indication de *où*** la mémoire est allouée, alors que `tracemalloc` le permet très simplement.
7. Unité fixe en KB, peu lisible pour des centaines de Mo.

**Améliorations**
- Séparer les deux mesures : un décorateur ou une option `memory=True` qui **n'active pas cProfile**, ou au minimum un avertissement indiquant que les temps sont faussés en mode mémoire.
- Ne démarrer et arrêter `tracemalloc` que si l'on est le premier à l'avoir démarré (`tracemalloc.is_tracing()`). Utiliser `tracemalloc.reset_peak()` (Python ≥ 3.9) pour mesurer un pic local même si le traçage tourne déjà.
- Afficher le **top N des lignes qui allouent** :
  ```python
  snap = tracemalloc.take_snapshot()
  for stat in snap.statistics("lineno")[:10]:
      print(stat)
  ```
  On peut aussi afficher la différence entre deux instantanés, avant et après (`snap_after.compare_to(snap_before, "lineno")`).
- Formatage automatique des unités (B, KiB, MiB, GiB).
- Optionnellement, RSS via `resource.getrusage` (Unix) ou `psutil`, en dépendance optionnelle.

---

### 2.6 `profile_with_memory_graph`

**Ce qui est fait** : un thread relève `tracemalloc.get_traced_memory()` toutes les 10 ms, puis trace une courbe matplotlib et appelle `plt.show()`.

**Problèmes spécifiques**
1. **Blocage du processus en cas d'exception (B6)** : le thread non-daemon tourne indéfiniment, et le programme ne s'arrête plus.
2. **`plt.show()` est bloquant** : l'exécution du programme client est suspendue tant que la fenêtre n'est pas fermée. Sur un serveur, en CI ou en SSH (sans affichage), la fenêtre ne s'ouvre pas et la courbe est perdue (avertissement du backend `Agg`).
3. **Fuite de figures** : `plt.figure()` sans `plt.close()`. Après une vingtaine d'appels, matplotlib émet un avertissement sur le nombre de figures ouvertes, et la mémoire n'est pas rendue.
4. **Échantillonnage peu fiable** : le thread a besoin du GIL. Pendant une boucle Python intensive, il est peu servi, et le code natif (qui garde le GIL) bloque les relevés. Les pics brefs (moins de 10 ms) sont manqués, alors que `tracemalloc` connaît le vrai pic. Le relevé « peak » n'est d'ailleurs pas exploité dans la boucle.
5. Le thread d'échantillonnage s'exécute **pendant** que cProfile est actif. Il n'est pas profilé lui-même (cProfile ne suit que le thread qui l'a lancé), mais il ralentit le thread principal et fausse les temps.
6. `time.time()` n'est pas monotone : il faut utiliser `time.perf_counter()`.
7. Import global de matplotlib (voir B2), coûteux au démarrage (de plusieurs centaines de ms à plus d'une seconde) même si on n'utilise que `@profile`.
8. Le titre du graphique ne contient ni le pic ni la durée.

**Améliorations**
- `try/finally` pour arrêter et `join()` le thread, et `daemon=True` par sécurité.
- **Import paresseux** de matplotlib dans la fonction, avec un message clair si absent (« installez `averon-profiler[plot]` »).
- **Sauvegarde dans un fichier par défaut** (`plt.savefig(f"{name}_memory.png")`), et `show=True` en option. Toujours appeler `plt.close(fig)`. Utiliser l'API orientée objet (`fig, ax = plt.subplots()`) plutôt que l'état global `plt`.
- Rendre l'intervalle d'échantillonnage paramétrable. Afficher le pic réel (ligne horizontale) et la durée. Exporter les données brutes (CSV ou liste retournée) pour pouvoir les analyser autrement.
- Pour un suivi mémoire précis dans le temps, envisager de s'appuyer sur un outil dédié : **[memray](https://github.com/bloomberg/memray)** (flamegraphs mémoire, natif inclus) ou **memory_profiler** (ce dernier n'est plus maintenu).

---

### 2.7 Tests (`tests/test_profiler.py`)

**Ce qui est fait** : 5 tests `unittest`, un par décorateur, plus un second test pour le graphique.

**Problèmes**
1. **Ils ne passent pas** : l'import échoue (B1), et matplotlib n'est pas installé par le paquet (B2).
2. Ils ne vérifient que la **valeur de retour**. Rien ne contrôle que le rapport est produit, que la mémoire est mesurée, ou que le graphique est généré.
3. Les tests du graphique sont **lents et non déterministes** : environ 1,6 s de `sleep`, des données aléatoires, et `plt.show()` qui **bloque** en environnement graphique (le test attend qu'on ferme la fenêtre).
4. `test_profile_with_memory_graph_2` (Fibonacci) garde en mémoire les 100 000 premiers nombres de Fibonacci, soit **environ 440 Mo** sous `tracemalloc` (×14 plus lent). C'est lourd pour un test unitaire.
5. Aucun test des cas limites, qui sont justement ceux qui cassent : exception, récursion, imbrication, async concurrent, préservation de `__name__`.
6. Pas de CI : rien ne signale que la branche principale est cassée.

**Améliorations**
- Passer à **pytest** (plus concis), avec `pytest-asyncio` pour l'async.
- Capturer la sortie (`capsys`) et vérifier son contenu (présence de `ncalls`, du nom de fonction, de `Peak memory`).
- Forcer `MPLBACKEND=Agg` dans les tests, sauvegarder dans `tmp_path` et vérifier que le fichier PNG existe.
- Ajouter des tests de régression pour B3 à B6 : une exception est propagée **et** le profileur suivant fonctionne, la récursion fonctionne, aucun thread ne reste vivant, `tracemalloc.is_tracing()` revient à son état initial, `wraps` est respecté.
- Réduire la charge des tests mémoire (quelques Mo suffisent) et supprimer l'aléatoire (ou fixer `random.seed`).
- Ajouter une **GitHub Action** qui lance les tests sur plusieurs versions de Python (3.9 à 3.13). Les bugs B4 et B5 n'existent qu'à partir de la 3.12, ce qui montre l'intérêt d'une matrice.

---

### 2.8 Qualité de code générale

- **Docstrings** : le module annonce seulement 2 fonctions sur 4. Les docstrings de `profile`, `profile_async` et `profile_with_memory` sont presque identiques et peu informatives (aucun paramètre, sortie ou limite décrits).
- **Pas d'annotations de type** : ajouter `ParamSpec` / `TypeVar` pour que les décorateurs conservent la signature dans les IDE et avec mypy :
  ```python
  P = ParamSpec("P"); R = TypeVar("R")
  def profile(fnc: Callable[P, R]) -> Callable[P, R]: ...
  ```
  Ajouter aussi un fichier `py.typed`.
- Pas d'outillage qualité : ajouter `ruff` (lint et format) et `mypy`, éventuellement via `pre-commit`.
- Messages en anglais avec des fautes (« asyncroneous ») : harmoniser.
- Le `.gitignore` standard GitHub est correct. On peut y ajouter `*.prof` et `*_memory.png` si ces sorties sont introduites.

---

## 3. Plan d'action recommandé

**Étape 1 : rendre le paquet utilisable (environ 1 h)**
1. Exporter `profile_with_memory_graph` dans `__init__.py` (B1).
2. Importer matplotlib de façon paresseuse et le déclarer en extra optionnel (B2).
3. Ajouter `functools.wraps` et des `try/finally` partout (B3, B6). Rendre le thread `daemon`.
4. Ajouter un garde de réentrance pour la récursion, l'imbrication et l'async concurrent (B4, B5).
5. Remplacer `plt.show()` par `savefig` + `close` par défaut.
6. Corriger les tests et ajouter une CI minimale.

**Étape 2 : rendre l'outil agréable à utiliser**
7. Un cœur commun (context manager `profiled`) et un décorateur unique paramétrable (`sort`, `limit`, `memory`, `output`, `dump`), avec détection automatique de l'async.
8. Le top des lignes qui allouent via `tracemalloc` snapshot, et des unités lisibles.
9. Désactivation par variable d'environnement, sortie via `logging`.
10. `pyproject.toml`, nom de paquet unique, README complet avec exemples, annotations de type.

**Étape 3 : pistes au-delà**
11. Export `.prof` pour snakeviz ou tuna, et données mémoire brutes.
12. Option `@timed` légère (temps réel seul, quasi gratuit), utile en async et en production.
13. Agrégation sur plusieurs appels : cumuler les stats d'une fonction appelée N fois (`pstats.Stats.add`) et afficher le rapport à la sortie du programme (`atexit`), plutôt qu'à chaque appel.
14. Selon les besoins, s'appuyer sur pyinstrument (async, rapports HTML) ou memray (mémoire native) plutôt que de tout réimplémenter, en gardant ce paquet comme une fine couche de confort.

---

## Annexe : reproduction des problèmes

Les comportements cités ont été vérifiés dans un environnement virtuel (Python 3.13, matplotlib installé, `MPLBACKEND=Agg`) :

| Scénario | Résultat observé |
|---|---|
| `pip install -e .` puis `import profiler` | `ModuleNotFoundError: No module named 'matplotlib'` |
| `python -m unittest tests.test_profiler` | `ImportError: cannot import name 'profile_with_memory_graph'` |
| `@profile` sur une fonction récursive (`fact(3)`) | `ValueError: tool 2 is already in use` |
| `@profile` qui lève une exception, puis un autre `@profile` | le second lève `ValueError: tool 2 is already in use` |
| `asyncio.gather(f(), f())` avec `@profile_async` | `ValueError: tool 2 is already in use` |
| `@profile_with_memory` imbriqué | `ValueError: tool 2 is already in use` |
| `@profile_with_memory_graph` qui lève une exception | thread `sample_memory` toujours vivant, `tracemalloc` toujours actif, **le processus ne se termine pas** |
| `fact.__name__` après décoration | `"inner"` (métadonnées perdues) |
| Surcoût de `tracemalloc` sur une boucle de `str()` | ×14 |
