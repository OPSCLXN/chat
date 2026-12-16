#ifndef HTTP_H
#define HTTP_H

#include <stddef.h>

/* Corps d'une reponse HTTP + code de statut. */
typedef struct {
    char  *data;    /* malloc'd, termine par '\0' ; a liberer par l'appelant */
    size_t len;
    long   status;  /* code HTTP (200, 400, ...) */
} http_response;

/* A appeler une fois au demarrage / a la fin du programme. */
int  http_global_init(void);
void http_global_cleanup(void);

/* Requete GET. Renvoie 0 si la requete a abouti au niveau transport
   (meme avec un statut 4xx/5xx : le corps est quand meme rempli),
   -1 en cas d'echec reseau (errbuf recoit alors le message).
   En cas de succes, liberer resp->data via http_response_free(). */
int http_get(const char *url, http_response *resp, char *errbuf, size_t errlen);

void http_response_free(http_response *resp);

/* Echappe une chaine pour l'inclure dans une URL.
   Renvoie une chaine malloc'd a liberer avec free(), ou NULL. */
char *http_url_escape(const char *s);

#endif /* HTTP_H */
