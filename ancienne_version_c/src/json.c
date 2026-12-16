#include "json.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Profondeur d'imbrication maximale : protege la pile contre un document
   pathologique ("[[[[[[...]]]]]]"). */
#define JSON_MAX_DEPTH 256

/* ------------------------------------------------------------------ */
/* Tampon de chaine extensible                                         */
/* ------------------------------------------------------------------ */

typedef struct {
    char  *data;
    size_t len;
    size_t cap;
    int    oom;   /* passe a 1 si une allocation a echoue */
} strbuf;

static void sb_reserve(strbuf *sb, size_t extra) {
    if (sb->oom) return;
    if (sb->len + extra + 1 <= sb->cap) return;
    size_t cap = sb->cap ? sb->cap : 64;
    while (cap < sb->len + extra + 1) cap *= 2;
    char *p = realloc(sb->data, cap);
    if (!p) { sb->oom = 1; return; }
    sb->data = p;
    sb->cap  = cap;
}

static void sb_putn(strbuf *sb, const char *s, size_t n) {
    sb_reserve(sb, n);
    if (sb->oom) return;
    memcpy(sb->data + sb->len, s, n);
    sb->len += n;
    sb->data[sb->len] = '\0';
}

static void sb_putc(strbuf *sb, char c) { sb_putn(sb, &c, 1); }
static void sb_puts(strbuf *sb, const char *s) { sb_putn(sb, s, strlen(s)); }

/* ------------------------------------------------------------------ */
/* Parseur                                                             */
/* ------------------------------------------------------------------ */

typedef struct {
    const char *p;
    int         depth;
} parser;

static json_value *parse_value(parser *ps);

static void skip_ws(parser *ps) {
    while (*ps->p == ' ' || *ps->p == '\t' || *ps->p == '\n' || *ps->p == '\r')
        ps->p++;
}

static json_value *new_value(json_type type) {
    json_value *v = calloc(1, sizeof *v);
    if (v) v->type = type;
    return v;
}

static int hex4(const char *s, unsigned *out) {
    unsigned v = 0;
    for (int i = 0; i < 4; i++) {
        char c = s[i];
        v <<= 4;
        if      (c >= '0' && c <= '9') v |= (unsigned)(c - '0');
        else if (c >= 'a' && c <= 'f') v |= (unsigned)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') v |= (unsigned)(c - 'A' + 10);
        else return -1;
    }
    *out = v;
    return 0;
}

static void put_utf8(strbuf *sb, unsigned cp) {
    char b[4];
    if (cp < 0x80) {
        b[0] = (char)cp;
        sb_putn(sb, b, 1);
    } else if (cp < 0x800) {
        b[0] = (char)(0xC0 | (cp >> 6));
        b[1] = (char)(0x80 | (cp & 0x3F));
        sb_putn(sb, b, 2);
    } else if (cp < 0x10000) {
        b[0] = (char)(0xE0 | (cp >> 12));
        b[1] = (char)(0x80 | ((cp >> 6) & 0x3F));
        b[2] = (char)(0x80 | (cp & 0x3F));
        sb_putn(sb, b, 3);
    } else {
        b[0] = (char)(0xF0 | (cp >> 18));
        b[1] = (char)(0x80 | ((cp >> 12) & 0x3F));
        b[2] = (char)(0x80 | ((cp >> 6) & 0x3F));
        b[3] = (char)(0x80 | (cp & 0x3F));
        sb_putn(sb, b, 4);
    }
}

/* Lit une chaine JSON (ps->p pointe sur le guillemet ouvrant).
   Renvoie le contenu decode (malloc'd) ou NULL si invalide. */
static char *parse_string_raw(parser *ps) {
    if (*ps->p != '"') return NULL;
    ps->p++;

    strbuf sb = {0};
    sb_reserve(&sb, 16);
    if (sb.oom) return NULL;
    sb.data[0] = '\0';                                  /* cas de la chaine vide "" */

    for (;;) {
        unsigned char c = (unsigned char)*ps->p;
        if (c == '\0' || c < 0x20) goto fail;          /* fin ou caractere de controle brut */
        if (c == '"') { ps->p++; break; }
        if (c != '\\') { sb_putc(&sb, (char)c); ps->p++; continue; }

        ps->p++;                                        /* sequence d'echappement */
        switch (*ps->p) {
        case '"':  sb_putc(&sb, '"');  break;
        case '\\': sb_putc(&sb, '\\'); break;
        case '/':  sb_putc(&sb, '/');  break;
        case 'b':  sb_putc(&sb, '\b'); break;
        case 'f':  sb_putc(&sb, '\f'); break;
        case 'n':  sb_putc(&sb, '\n'); break;
        case 'r':  sb_putc(&sb, '\r'); break;
        case 't':  sb_putc(&sb, '\t'); break;
        case 'u': {
            unsigned cp;
            if (hex4(ps->p + 1, &cp) != 0) goto fail;
            ps->p += 4;
            if (cp >= 0xD800 && cp <= 0xDBFF) {         /* paire de substitution */
                unsigned lo;
                if (ps->p[1] == '\\' && ps->p[2] == 'u'
                    && hex4(ps->p + 3, &lo) == 0 && lo >= 0xDC00 && lo <= 0xDFFF) {
                    cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                    ps->p += 6;
                } else {
                    cp = 0xFFFD;                        /* moitie orpheline */
                }
            } else if (cp >= 0xDC00 && cp <= 0xDFFF) {
                cp = 0xFFFD;
            }
            put_utf8(&sb, cp);
            break;
        }
        default:
            goto fail;
        }
        ps->p++;
    }

    if (sb.oom) goto fail;
    return sb.data;

fail:
    free(sb.data);
    return NULL;
}

static json_value *parse_number(parser *ps) {
    const char *start = ps->p;
    const char *q = ps->p;

    if (*q == '-') q++;
    if (*q == '0') {
        q++;
    } else if (*q >= '1' && *q <= '9') {
        while (*q >= '0' && *q <= '9') q++;
    } else {
        return NULL;
    }
    if (*q == '.') {
        q++;
        if (!(*q >= '0' && *q <= '9')) return NULL;
        while (*q >= '0' && *q <= '9') q++;
    }
    if (*q == 'e' || *q == 'E') {
        q++;
        if (*q == '+' || *q == '-') q++;
        if (!(*q >= '0' && *q <= '9')) return NULL;
        while (*q >= '0' && *q <= '9') q++;
    }

    json_value *v = new_value(JSON_NUMBER);
    if (!v) return NULL;
    size_t n = (size_t)(q - start);
    v->text = malloc(n + 1);
    if (!v->text) { free(v); return NULL; }
    memcpy(v->text, start, n);
    v->text[n] = '\0';
    v->number = strtod(v->text, NULL);
    ps->p = q;
    return v;
}

static int match_word(parser *ps, const char *w) {
    size_t n = strlen(w);
    if (strncmp(ps->p, w, n) != 0) return 0;
    ps->p += n;
    return 1;
}

/* Tableau ou objet. Les elements sont chaines par ->next. */
static json_value *parse_container(parser *ps, int is_object) {
    char close = is_object ? '}' : ']';
    if (++ps->depth > JSON_MAX_DEPTH) return NULL;

    json_value *v = new_value(is_object ? JSON_OBJECT : JSON_ARRAY);
    if (!v) return NULL;
    ps->p++;                                            /* '[' ou '{' */

    skip_ws(ps);
    if (*ps->p == close) { ps->p++; ps->depth--; return v; }

    json_value **tail = &v->child;
    for (;;) {
        char *key = NULL;
        skip_ws(ps);
        if (is_object) {
            key = parse_string_raw(ps);
            if (!key) goto fail;
            skip_ws(ps);
            if (*ps->p != ':') { free(key); goto fail; }
            ps->p++;
        }

        json_value *item = parse_value(ps);
        if (!item) { free(key); goto fail; }
        item->key = key;
        *tail = item;
        tail = &item->next;

        skip_ws(ps);
        if (*ps->p == ',') { ps->p++; continue; }
        if (*ps->p == close) { ps->p++; break; }
        goto fail;
    }

    ps->depth--;
    return v;

fail:
    json_free(v);
    return NULL;
}

static json_value *parse_value(parser *ps) {
    skip_ws(ps);
    switch (*ps->p) {
    case '{': return parse_container(ps, 1);
    case '[': return parse_container(ps, 0);
    case '"': {
        char *s = parse_string_raw(ps);
        if (!s) return NULL;
        json_value *v = new_value(JSON_STRING);
        if (!v) { free(s); return NULL; }
        v->text = s;
        return v;
    }
    case 't': return match_word(ps, "true")  ? new_value(JSON_TRUE)  : NULL;
    case 'f': return match_word(ps, "false") ? new_value(JSON_FALSE) : NULL;
    case 'n': return match_word(ps, "null")  ? new_value(JSON_NULL)  : NULL;
    default:  return parse_number(ps);
    }
}

json_value *json_parse(const char *text) {
    if (!text) return NULL;
    parser ps = { text, 0 };
    /* Ignore un eventuel BOM UTF-8. */
    if ((unsigned char)ps.p[0] == 0xEF && (unsigned char)ps.p[1] == 0xBB
        && (unsigned char)ps.p[2] == 0xBF)
        ps.p += 3;

    json_value *v = parse_value(&ps);
    if (!v) return NULL;
    skip_ws(&ps);
    if (*ps.p != '\0') {                                /* donnees en trop */
        json_free(v);
        return NULL;
    }
    return v;
}

void json_free(json_value *v) {
    while (v) {
        json_value *next = v->next;
        json_free(v->child);
        free(v->key);
        free(v->text);
        free(v);
        v = next;
    }
}

/* ------------------------------------------------------------------ */
/* Acces                                                               */
/* ------------------------------------------------------------------ */

json_value *json_get(const json_value *obj, const char *key) {
    if (!obj || obj->type != JSON_OBJECT || !key) return NULL;
    for (json_value *c = obj->child; c; c = c->next)
        if (c->key && strcmp(c->key, key) == 0) return c;
    return NULL;
}

size_t json_array_size(const json_value *arr) {
    if (!arr || arr->type != JSON_ARRAY) return 0;
    size_t n = 0;
    for (json_value *c = arr->child; c; c = c->next) n++;
    return n;
}

json_value *json_array_get(const json_value *arr, size_t index) {
    if (!arr || arr->type != JSON_ARRAY) return NULL;
    json_value *c = arr->child;
    while (c && index--) c = c->next;
    return c;
}

const char *json_string(const json_value *v) {
    return (v && v->type == JSON_STRING) ? v->text : NULL;
}

int json_is_number(const json_value *v) {
    return v && v->type == JSON_NUMBER;
}

/* ------------------------------------------------------------------ */
/* Serialisation                                                       */
/* ------------------------------------------------------------------ */

static void print_string(strbuf *sb, const char *s) {
    sb_putc(sb, '"');
    for (; *s; s++) {
        unsigned char c = (unsigned char)*s;
        switch (c) {
        case '"':  sb_puts(sb, "\\\""); break;
        case '\\': sb_puts(sb, "\\\\"); break;
        case '\b': sb_puts(sb, "\\b");  break;
        case '\f': sb_puts(sb, "\\f");  break;
        case '\n': sb_puts(sb, "\\n");  break;
        case '\r': sb_puts(sb, "\\r");  break;
        case '\t': sb_puts(sb, "\\t");  break;
        default:
            if (c < 0x20) {
                char esc[8];
                snprintf(esc, sizeof esc, "\\u%04x", c);
                sb_puts(sb, esc);
            } else {
                sb_putc(sb, (char)c);                   /* UTF-8 tel quel */
            }
        }
    }
    sb_putc(sb, '"');
}

static void indent(strbuf *sb, int level) {
    for (int i = 0; i < level; i++) sb_putc(sb, '\t');
}

static void print_value(strbuf *sb, const json_value *v, int level) {
    switch (v->type) {
    case JSON_NULL:   sb_puts(sb, "null");  break;
    case JSON_FALSE:  sb_puts(sb, "false"); break;
    case JSON_TRUE:   sb_puts(sb, "true");  break;
    case JSON_NUMBER: sb_puts(sb, v->text); break;
    case JSON_STRING: print_string(sb, v->text); break;
    case JSON_ARRAY:
    case JSON_OBJECT: {
        int obj = v->type == JSON_OBJECT;
        sb_putc(sb, obj ? '{' : '[');
        if (!v->child) { sb_putc(sb, obj ? '}' : ']'); break; }
        sb_putc(sb, '\n');
        for (const json_value *c = v->child; c; c = c->next) {
            indent(sb, level + 1);
            if (obj) {
                print_string(sb, c->key ? c->key : "");
                sb_puts(sb, ": ");
            }
            print_value(sb, c, level + 1);
            if (c->next) sb_putc(sb, ',');
            sb_putc(sb, '\n');
        }
        indent(sb, level);
        sb_putc(sb, obj ? '}' : ']');
        break;
    }
    }
}

char *json_print(const json_value *v) {
    if (!v) return NULL;
    strbuf sb = {0};
    print_value(&sb, v, 0);
    if (sb.oom) { free(sb.data); return NULL; }
    return sb.data;
}
