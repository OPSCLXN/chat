# chat

Petite application en C, **native Windows**, qui interroge l'**API officielle
Instagram** (*Instagram API with Instagram Login*) en s'authentifiant par
**jeton d'acces**. Aucun mot de passe n'est jamais manipule ni stocke.

Aucune bibliotheque externe : le HTTPS passe par **WinHTTP** (fourni avec
Windows) et le JSON par un petit parseur integre (`src/json.c`). Le binaire
`chat.exe` ne depend que de DLL systeme.

## Ce que ça fait

```
chat whoami               # id, username et type du compte connecte
chat media [limit]        # liste tes derniers medias (defaut: 10, max: 100)
chat media-detail <id>    # detail JSON d'un media
chat refresh              # prolonge le jeton longue duree (~60 jours)
```

## 1. Compilateur

Il faut `gcc` de MinGW-w64. Avec MSYS2 (<https://www.msys2.org/>), dans le
terminal **MSYS2 UCRT64** :

```bash
pacman -S mingw-w64-ucrt-x86_64-gcc make
```

## 2. Compiler

Depuis PowerShell ou cmd, dans le dossier du projet :

```powershell
.\build.bat
```

(`build.bat` utilise le `gcc` du PATH, sinon `C:\msys64\ucrt64\bin\gcc.exe`.)

Ou depuis le terminal MSYS2 UCRT64 : `make`.

Le binaire `chat.exe` est genere a la racine du projet.

## 3. Obtenir un jeton d'acces (voie officielle)

L'API Instagram ne fonctionne qu'avec un **compte professionnel** (Business ou
Creator) et un jeton OAuth. En resume :

1. Compte Instagram en **professionnel** (Reglages → Type de compte).
2. Cree une app sur <https://developers.facebook.com/> → ajoute le produit
   **Instagram** → configuration *Instagram API with Instagram Login*.
3. Genere un **jeton d'acces** (bouton *Generate token* dans le tableau de bord,
   ou via le *Graph API Explorer*). Tu obtiens d'abord un jeton **courte duree**.
4. (Recommande) echange-le contre un jeton **longue duree** (~60 jours) :

   ```powershell
   curl.exe "https://graph.instagram.com/access_token?grant_type=ig_exchange_token&client_secret=TON_SECRET&access_token=JETON_COURT"
   ```

   Ensuite, `chat refresh` suffit pour le prolonger (sans client_secret).

Documentation : <https://developers.facebook.com/docs/instagram-platform>

## 4. Lancer

Le jeton est cherche dans cet ordre : `--token`, puis la variable
d'environnement `IG_ACCESS_TOKEN`, puis un fichier `.env` (dossier courant,
sinon dossier de `chat.exe`).

```powershell
# option A : fichier .env (le plus simple, lu automatiquement)
copy .env.example .env      # puis remplace la valeur dans .env
.\chat.exe whoami

# option B : variable d'environnement (PowerShell, pour la session en cours)
$env:IG_ACCESS_TOKEN = "ton_jeton"
.\chat.exe media 5

# option C : en ligne de commande
.\chat.exe --token "ton_jeton" media-detail 17895695668004550
```

En cmd, l'option B s'ecrit `set IG_ACCESS_TOKEN=ton_jeton`.

## Securite

- Le jeton est un secret : ne le mets pas en dur dans le code, ne le committe
  pas (`.env` est dans `.gitignore`).
- Prefere `.env` ou la variable d'environnement a `--token` : un argument de
  ligne de commande est visible par les autres programmes (gestionnaire des
  taches, historique du terminal).
- Un jeton peut etre revoque a tout moment depuis les reglages de l'app Meta.
- Respecte les conditions d'utilisation et les quotas de l'API Instagram.

## Structure

```
src/http.{c,h}   client HTTPS WinHTTP (GET + echappement URL)
src/json.{c,h}   parseur / affichage JSON minimal, sans dependance
src/ig.{c,h}     appels a l'API Instagram
src/main.c       interface en ligne de commande + lecture du jeton (.env)
build.bat        compilation depuis PowerShell / cmd
Makefile         compilation depuis MSYS2 (make)
```
