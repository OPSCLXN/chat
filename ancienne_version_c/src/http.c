/* Client HTTP natif Windows, base sur WinHTTP (fourni avec Windows :
   pas de libcurl a installer). TLS, proxy systeme et redirections sont
   geres par Windows. */

#include "http.h"

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winhttp.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define HTTP_USER_AGENT  L"chat/0.1 (WinHTTP)"
#define HTTP_TIMEOUT_MS  30000

static HINTERNET g_session = NULL;

/* Ecrit dans errbuf le message Windows (en UTF-8) correspondant a code. */
static void format_error(DWORD code, const char *what, char *errbuf, size_t errlen) {
    if (!errbuf || !errlen) return;

    wchar_t wmsg[512] = L"";
    DWORD n = 0;
    if (code >= WINHTTP_ERROR_BASE && code <= WINHTTP_ERROR_LAST)
        n = FormatMessageW(FORMAT_MESSAGE_FROM_HMODULE | FORMAT_MESSAGE_IGNORE_INSERTS,
                           GetModuleHandleW(L"winhttp.dll"), code, 0,
                           wmsg, (DWORD)(sizeof wmsg / sizeof wmsg[0]), NULL);
    if (n == 0)
        n = FormatMessageW(FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS,
                           NULL, code, 0,
                           wmsg, (DWORD)(sizeof wmsg / sizeof wmsg[0]), NULL);
    while (n > 0 && (wmsg[n - 1] == L'\r' || wmsg[n - 1] == L'\n' || wmsg[n - 1] == L' '))
        wmsg[--n] = L'\0';

    char msg[1024] = "";
    if (n > 0)
        WideCharToMultiByte(CP_UTF8, 0, wmsg, -1, msg, (int)sizeof msg, NULL, NULL);

    snprintf(errbuf, errlen, "%s : erreur %lu%s%s", what, (unsigned long)code,
             msg[0] ? " - " : "", msg);
}

/* UTF-8 -> UTF-16 (malloc'd). */
static wchar_t *utf8_to_wide(const char *s) {
    int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s, -1, NULL, 0);
    if (n <= 0) return NULL;
    wchar_t *w = malloc((size_t)n * sizeof *w);
    if (w && MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s, -1, w, n) <= 0) {
        free(w);
        return NULL;
    }
    return w;
}

static wchar_t *wide_ndup(const wchar_t *s, size_t n) {
    wchar_t *d = malloc((n + 1) * sizeof *d);
    if (d) {
        memcpy(d, s, n * sizeof *d);
        d[n] = L'\0';
    }
    return d;
}

int http_global_init(void) {
    /* Proxy automatique (Windows 8.1+), sinon proxy par defaut. */
    g_session = WinHttpOpen(HTTP_USER_AGENT, WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
                            WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
    if (!g_session)
        g_session = WinHttpOpen(HTTP_USER_AGENT, WINHTTP_ACCESS_TYPE_DEFAULT_PROXY,
                                WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
    if (!g_session) return -1;

    WinHttpSetTimeouts(g_session, HTTP_TIMEOUT_MS, HTTP_TIMEOUT_MS,
                       HTTP_TIMEOUT_MS, HTTP_TIMEOUT_MS);
    return 0;
}

void http_global_cleanup(void) {
    if (g_session) {
        WinHttpCloseHandle(g_session);
        g_session = NULL;
    }
}

int http_get(const char *url, http_response *resp, char *errbuf, size_t errlen) {
    int        ret     = -1;
    wchar_t   *wurl    = NULL;
    wchar_t   *host    = NULL;
    wchar_t   *path    = NULL;
    HINTERNET  connect = NULL;
    HINTERNET  request = NULL;
    char      *data    = NULL;
    size_t     len     = 0;
    char       dummy[1];

    if (!errbuf || !errlen) { errbuf = dummy; errlen = sizeof dummy; }

    if (!g_session) {
        snprintf(errbuf, errlen, "http_global_init() n'a pas ete appele");
        return -1;
    }

    wurl = utf8_to_wide(url);
    if (!wurl) {
        snprintf(errbuf, errlen, "URL invalide (UTF-8)");
        goto done;
    }

    /* Decoupe l'URL : schema, hote, port, chemin + query. */
    URL_COMPONENTS uc;
    memset(&uc, 0, sizeof uc);
    uc.dwStructSize      = sizeof uc;
    uc.dwSchemeLength    = (DWORD)-1;
    uc.dwHostNameLength  = (DWORD)-1;
    uc.dwUrlPathLength   = (DWORD)-1;
    uc.dwExtraInfoLength = (DWORD)-1;
    if (!WinHttpCrackUrl(wurl, 0, 0, &uc)) {
        format_error(GetLastError(), "URL invalide", errbuf, errlen);
        goto done;
    }

    host = wide_ndup(uc.lpszHostName, uc.dwHostNameLength);
    /* Le chemin et la query (ExtraInfo) sont contigus dans l'URL. */
    path = uc.dwUrlPathLength
         ? wide_ndup(uc.lpszUrlPath, uc.dwUrlPathLength + uc.dwExtraInfoLength)
         : wide_ndup(L"/", 1);
    if (!host || !path) {
        snprintf(errbuf, errlen, "Memoire insuffisante");
        goto done;
    }

    connect = WinHttpConnect(g_session, host, uc.nPort, 0);
    if (!connect) {
        format_error(GetLastError(), "WinHttpConnect", errbuf, errlen);
        goto done;
    }

    DWORD flags = (uc.nScheme == INTERNET_SCHEME_HTTPS) ? WINHTTP_FLAG_SECURE : 0;
    request = WinHttpOpenRequest(connect, L"GET", path, NULL, WINHTTP_NO_REFERER,
                                 WINHTTP_DEFAULT_ACCEPT_TYPES, flags);
    if (!request) {
        format_error(GetLastError(), "WinHttpOpenRequest", errbuf, errlen);
        goto done;
    }

    /* Accepte les reponses compressees (gzip/deflate) : Windows decompresse. */
    DWORD decomp = WINHTTP_DECOMPRESSION_FLAG_ALL;
    WinHttpSetOption(request, WINHTTP_OPTION_DECOMPRESSION, &decomp, sizeof decomp);

    if (!WinHttpSendRequest(request, WINHTTP_NO_ADDITIONAL_HEADERS, 0,
                            WINHTTP_NO_REQUEST_DATA, 0, 0, 0)) {
        format_error(GetLastError(), "Envoi de la requete", errbuf, errlen);
        goto done;
    }
    if (!WinHttpReceiveResponse(request, NULL)) {
        format_error(GetLastError(), "Reception de la reponse", errbuf, errlen);
        goto done;
    }

    DWORD status = 0, size = sizeof status;
    WinHttpQueryHeaders(request, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                        WINHTTP_HEADER_NAME_BY_INDEX, &status, &size,
                        WINHTTP_NO_HEADER_INDEX);

    /* Lit le corps, y compris pour les statuts 4xx/5xx (erreurs JSON). */
    for (;;) {
        char  chunk[8192];
        DWORD got = 0;
        if (!WinHttpReadData(request, chunk, sizeof chunk, &got)) {
            format_error(GetLastError(), "Lecture de la reponse", errbuf, errlen);
            goto done;
        }
        if (got == 0) break;

        char *p = realloc(data, len + got + 1);
        if (!p) {
            snprintf(errbuf, errlen, "Memoire insuffisante");
            goto done;
        }
        data = p;
        memcpy(data + len, chunk, got);
        len += got;
        data[len] = '\0';
    }

    resp->data   = data ? data : calloc(1, 1);
    resp->len    = len;
    resp->status = (long)status;
    data = NULL;   /* appartient desormais a resp */
    ret  = 0;

done:
    free(data);
    if (request) WinHttpCloseHandle(request);
    if (connect) WinHttpCloseHandle(connect);
    free(path);
    free(host);
    free(wurl);
    return ret;
}

void http_response_free(http_response *resp) {
    if (resp) {
        free(resp->data);
        resp->data = NULL;
        resp->len  = 0;
    }
}

/* Encodage "pourcent" RFC 3986 : seuls A-Z a-z 0-9 - . _ ~ restent tels quels
   (meme comportement que curl_easy_escape). */
char *http_url_escape(const char *s) {
    static const char hex[] = "0123456789ABCDEF";
    size_t n = strlen(s);
    char *out = malloc(n * 3 + 1);
    if (!out) return NULL;

    char *o = out;
    for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
        unsigned char c = *p;
        if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
            (c >= '0' && c <= '9') || c == '-' || c == '.' || c == '_' || c == '~') {
            *o++ = (char)c;
        } else {
            *o++ = '%';
            *o++ = hex[c >> 4];
            *o++ = hex[c & 0x0F];
        }
    }
    *o = '\0';
    return out;
}
