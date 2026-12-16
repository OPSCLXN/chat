#ifndef IG_H
#define IG_H

/* Chaque fonction affiche le resultat sur stdout et renvoie 0 en cas de
   succes, une valeur non nulle en cas d'erreur (message deja ecrit sur
   stderr). Le token est un jeton d'acces Instagram (jamais un mot de passe). */

int ig_whoami(const char *token);
int ig_media(const char *token, int limit);
int ig_media_detail(const char *token, const char *media_id);
int ig_refresh(const char *token);

#endif /* IG_H */
