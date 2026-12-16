#include "ig.h"
#include "http.h"

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define TOKEN_VAR         "IG_ACCESS_TOKEN"
#define TOKEN_PLACEHOLDER "colle_ici_ton_jeton_dacces_instagram"

/* Jeton lu depuis un fichier .env (reste valable jusqu'a la fin du programme). */
static char g_env_token[2048];

/* Cherche "IG_ACCESS_TOKEN=..." dans le fichier .env donne.
   Accepte les commentaires (#), les espaces, "export " et les guillemets. */
static int read_env_file(const char *path) {
    FILE *f = fopen(path, "r");
    if (!f) return 0;

    char line[2048];
    int found = 0;
    while (!found && fgets(line, sizeof line, f)) {
        char *p = line;
        if ((unsigned char)p[0] == 0xEF && (unsigned char)p[1] == 0xBB
            && (unsigned char)p[2] == 0xBF)
            p += 3;                                     /* BOM UTF-8 (Bloc-notes) */
        while (*p == ' ' || *p == '\t') p++;
        if (strncmp(p, "export ", 7) == 0) p += 7;
        if (strncmp(p, TOKEN_VAR, strlen(TOKEN_VAR)) != 0) continue;
        p += strlen(TOKEN_VAR);
        while (*p == ' ' || *p == '\t') p++;
        if (*p != '=') continue;
        p++;
        while (*p == ' ' || *p == '\t') p++;

        size_t n = strcspn(p, "\r\n");
        while (n > 0 && (p[n - 1] == ' ' || p[n - 1] == '\t')) n--;
        if (n >= 2 && (p[0] == '"' || p[0] == '\'') && p[n - 1] == p[0]) {
            p++;
            n -= 2;
        }
        if (n > 0 && n < sizeof g_env_token) {
            memcpy(g_env_token, p, n);
            g_env_token[n] = '\0';
            found = 1;
        }
    }
    fclose(f);
    return found;
}

/* .env du dossier courant, sinon .env a cote de chat.exe. */
static const char *token_from_env_file(void) {
    if (read_env_file(".env")) return g_env_token;

    char exe[MAX_PATH];
    DWORD n = GetModuleFileNameA(NULL, exe, sizeof exe);
    if (n == 0 || n >= sizeof exe) return NULL;
    char *slash = strrchr(exe, '\\');
    if (!slash || (size_t)(slash - exe) + sizeof "\\.env" > sizeof exe) return NULL;
    strcpy(slash, "\\.env");
    return read_env_file(exe) ? g_env_token : NULL;
}

/* Le jeton vient de --token <valeur> en priorite, sinon de la variable
   d'environnement IG_ACCESS_TOKEN, sinon d'un fichier .env.
   On ne lit jamais de mot de passe. */
static const char *get_token(int argc, char **argv) {
    for (int i = 1; i < argc - 1; i++) {
        if (strcmp(argv[i], "--token") == 0)
            return argv[i + 1];
    }
    const char *t = getenv(TOKEN_VAR);
    if (t && *t) return t;
    return token_from_env_file();
}

static void usage(const char *prog) {
    fprintf(stderr,
        "Usage: %s [--token <jeton>] <commande> [args]\n"
        "\n"
        "Le jeton d'acces se lit dans --token, sinon la variable IG_ACCESS_TOKEN,\n"
        "sinon un fichier .env (dossier courant ou dossier de chat.exe).\n"
        "\n"
        "Commandes :\n"
        "  whoami               id, username et type du compte connecte\n"
        "  media [limit]        liste tes derniers medias (defaut: 10, max: 100)\n"
        "  media-detail <id>    detail JSON d'un media\n"
        "  refresh              prolonge le jeton longue duree (~60 jours)\n",
        prog);
}

int main(int argc, char **argv) {
    /* Les reponses de l'API sont en UTF-8 (emojis, accents dans les legendes). */
    SetConsoleOutputCP(CP_UTF8);

    const char *prog = "chat";
    if (argc < 2) { usage(prog); return 2; }

    /* Premiere valeur qui n'est ni --token ni son argument = la commande. */
    const char *cmd = NULL;
    int cmd_idx = -1;
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--token") == 0) { i++; continue; }
        cmd = argv[i];
        cmd_idx = i;
        break;
    }
    if (!cmd || strcmp(cmd, "help") == 0 || strcmp(cmd, "-h") == 0
        || strcmp(cmd, "--help") == 0) {
        usage(prog);
        return cmd ? 0 : 2;
    }

    const char *token = get_token(argc, argv);
    if (!token || !*token) {
        fprintf(stderr,
            "Aucun jeton d'acces. Passe --token <jeton>, definis IG_ACCESS_TOKEN\n"
            "ou cree un fichier .env (voir .env.example).\n");
        return 2;
    }
    if (strcmp(token, TOKEN_PLACEHOLDER) == 0) {
        fprintf(stderr,
            "Le jeton est encore la valeur d'exemple de .env.example :\n"
            "remplace-la par ton vrai jeton d'acces dans .env.\n");
        return 2;
    }

    if (http_global_init() != 0) {
        fprintf(stderr, "Impossible d'initialiser WinHTTP (erreur %lu)\n",
                (unsigned long)GetLastError());
        return 1;
    }

    int rc;
    if (strcmp(cmd, "whoami") == 0) {
        rc = ig_whoami(token);
    } else if (strcmp(cmd, "media") == 0) {
        int limit = 10;
        if (cmd_idx + 1 < argc) {
            int v = atoi(argv[cmd_idx + 1]);
            if (v > 0 && v <= 100) limit = v;
        }
        rc = ig_media(token, limit);
    } else if (strcmp(cmd, "media-detail") == 0) {
        if (cmd_idx + 1 >= argc) {
            fprintf(stderr, "media-detail attend un <id>\n");
            rc = 2;
        } else {
            rc = ig_media_detail(token, argv[cmd_idx + 1]);
        }
    } else if (strcmp(cmd, "refresh") == 0) {
        rc = ig_refresh(token);
    } else {
        usage(prog);
        rc = 2;
    }

    http_global_cleanup();
    return rc;
}
