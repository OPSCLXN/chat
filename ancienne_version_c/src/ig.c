#include "ig.h"
#include "http.h"
#include "json.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Base de l'API Instagram (API officielle avec Instagram Login). */
#define IG_API_BASE "https://graph.instagram.com"

/* Valeur d'un champ chaine, ou repli si absent / pas une chaine. */
static const char *str_or(const json_value *obj, const char *key, const char *fallback) {
    const char *s = json_string(json_get(obj, key));
    return s ? s : fallback;
}

/* Recupere une URL et parse le JSON. Gere le format d'erreur Instagram
   { "error": { "message": ..., "type": ... } }. Renvoie 0 et remplit *out
   en cas de succes (l'appelant doit alors json_free(*out)). */
static int fetch_json(const char *url, json_value **out) {
    http_response resp = {0};
    char err[512];
    if (http_get(url, &resp, err, sizeof err) != 0) {
        fprintf(stderr, "Erreur reseau : %s\n", err);
        return 1;
    }

    json_value *root = json_parse(resp.data);
    if (!root) {
        fprintf(stderr, "Reponse non-JSON (HTTP %ld) :\n%s\n",
                resp.status, (resp.data && resp.data[0]) ? resp.data : "(vide)");
        http_response_free(&resp);
        return 1;
    }

    json_value *error = json_get(root, "error");
    if (error) {
        fprintf(stderr, "Erreur API Instagram (HTTP %ld) : %s [%s]\n",
                resp.status,
                str_or(error, "message", "?"),
                str_or(error, "type", "?"));
        json_free(root);
        http_response_free(&resp);
        return 1;
    }

    http_response_free(&resp);
    *out = root;
    return 0;
}

/* Construit "<base><path>?<extra>&access_token=<token echappe>".
   extra peut etre NULL ou "". Renvoie une URL malloc'd a liberer. */
static char *build_url(const char *path, const char *token, const char *extra) {
    char *etok = http_url_escape(token);
    if (!etok) return NULL;
    size_t need = strlen(IG_API_BASE) + strlen(path) + strlen(etok) + 32
                + (extra ? strlen(extra) : 0);
    char *url = malloc(need);
    if (url) {
        if (extra && *extra)
            snprintf(url, need, "%s%s?%s&access_token=%s",
                     IG_API_BASE, path, extra, etok);
        else
            snprintf(url, need, "%s%s?access_token=%s",
                     IG_API_BASE, path, etok);
    }
    free(etok);
    return url;
}

int ig_whoami(const char *token) {
    char *url = build_url("/me", token, "fields=id,username,account_type");
    if (!url) { fprintf(stderr, "Memoire insuffisante\n"); return 1; }

    json_value *root = NULL;
    int rc = fetch_json(url, &root);
    free(url);
    if (rc) return rc;

    printf("Compte connecte :\n");
    printf("  id            : %s\n", str_or(root, "id", "?"));
    printf("  username      : %s\n", str_or(root, "username", "?"));
    printf("  account_type  : %s\n", str_or(root, "account_type", "?"));

    json_free(root);
    return 0;
}

int ig_media(const char *token, int limit) {
    char extra[128];
    snprintf(extra, sizeof extra,
             "fields=id,caption,media_type,permalink,timestamp&limit=%d", limit);

    char *url = build_url("/me/media", token, extra);
    if (!url) { fprintf(stderr, "Memoire insuffisante\n"); return 1; }

    json_value *root = NULL;
    int rc = fetch_json(url, &root);
    free(url);
    if (rc) return rc;

    json_value *data = json_get(root, "data");
    if (!data || data->type != JSON_ARRAY) {
        fprintf(stderr, "Reponse inattendue (pas de tableau 'data')\n");
        json_free(root);
        return 1;
    }

    size_t n = json_array_size(data);
    printf("%zu media(s) :\n", n);
    for (json_value *m = data->child; m; m = m->next) {
        printf("  [%s] %-11s %s\n",
               str_or(m, "id", "?"),
               str_or(m, "media_type", "?"),
               str_or(m, "timestamp", ""));

        const char *cap = str_or(m, "caption", "");
        if (cap[0]) {
            char line[80];
            snprintf(line, sizeof line, "%s", cap);
            char *nl = strchr(line, '\n'); /* premiere ligne de la legende */
            if (nl) *nl = '\0';
            printf("        %s\n", line);
        }
    }

    json_free(root);
    return 0;
}

int ig_media_detail(const char *token, const char *media_id) {
    char *eid = http_url_escape(media_id);
    if (!eid) { fprintf(stderr, "Memoire insuffisante\n"); return 1; }
    char path[160];
    snprintf(path, sizeof path, "/%s", eid);
    free(eid);

    char *url = build_url(path, token,
        "fields=id,caption,media_type,media_url,permalink,timestamp,username");
    if (!url) { fprintf(stderr, "Memoire insuffisante\n"); return 1; }

    json_value *root = NULL;
    int rc = fetch_json(url, &root);
    free(url);
    if (rc) return rc;

    char *pretty = json_print(root);
    if (pretty) {
        printf("%s\n", pretty);
        free(pretty);
    }

    json_free(root);
    return 0;
}

int ig_refresh(const char *token) {
    /* Prolonge un jeton longue duree (valable ~60 jours). */
    char *url = build_url("/refresh_access_token", token,
                          "grant_type=ig_refresh_token");
    if (!url) { fprintf(stderr, "Memoire insuffisante\n"); return 1; }

    json_value *root = NULL;
    int rc = fetch_json(url, &root);
    free(url);
    if (rc) return rc;

    json_value *exp = json_get(root, "expires_in");

    printf("Nouveau jeton longue duree :\n");
    printf("  access_token : %s\n", str_or(root, "access_token", "?"));
    if (json_is_number(exp))
        printf("  expires_in   : %ld secondes (~%ld jours)\n",
               (long)exp->number, (long)(exp->number / 86400));

    json_free(root);
    return 0;
}
