#ifndef JSON_H
#define JSON_H

#include <stddef.h>

/* Petit parseur JSON autonome (remplace cJSON : aucune dependance).
   Les chaines sont stockees en UTF-8 ; les sequences \uXXXX sont decodees. */

typedef enum {
    JSON_NULL,
    JSON_FALSE,
    JSON_TRUE,
    JSON_NUMBER,
    JSON_STRING,
    JSON_ARRAY,
    JSON_OBJECT
} json_type;

typedef struct json_value json_value;
struct json_value {
    json_type   type;
    char       *key;    /* nom du membre quand la valeur est dans un objet */
    char       *text;   /* JSON_STRING : contenu decode ; JSON_NUMBER : texte brut */
    double      number; /* JSON_NUMBER */
    json_value *child;  /* premier element d'un tableau / objet */
    json_value *next;   /* element suivant dans le tableau / objet parent */
};

/* Parse un document complet. Renvoie NULL si le texte n'est pas du JSON
   valide. Le resultat se libere avec json_free(). */
json_value *json_parse(const char *text);
void        json_free(json_value *v);

/* Acces aux donnees (tous tolerent v == NULL). */
json_value *json_get(const json_value *obj, const char *key); /* membre d'objet */
size_t      json_array_size(const json_value *arr);
json_value *json_array_get(const json_value *arr, size_t index);
const char *json_string(const json_value *v);   /* NULL si pas une chaine */
int         json_is_number(const json_value *v);

/* Serialise avec indentation. Renvoie une chaine malloc'd (free()) ou NULL. */
char *json_print(const json_value *v);

#endif /* JSON_H */
