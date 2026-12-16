"""Recherche de conversations, partagee par la ligne de commande et le
serveur MCP."""
from .instagram import Instagram

SEARCH_PAGES = 3          # pages de 20 conversations parcourues pour trouver un nom


def fetch_threads(ig: Instagram, count: int):
    """Les `count` conversations les plus recentes (pages de 20 au plus)."""
    threads, cursor, last = [], None, None
    while len(threads) < count:
        r = ig.inbox(cursor, limit=min(20, count - len(threads)))
        if r["status"] != "ok":
            return r, []
        last = r
        known = {t["id"] for t in threads}
        threads += [t for t in r["threads"] if t["id"] not in known]
        cursor = r["cursor"]
        if not cursor:
            break
    return last, threads[:count]


def resolve(ig: Instagram, ref: str, saved=None, allow_index: bool = True):
    """Renvoie (thread_id, titre) ou (None, message d'erreur).
    ref : identifiant, @pseudo (conversation a deux), nom, ou numero dans
    `saved` (la derniere liste affichee par "chat liste").
    allow_index=False : un nombre est toujours un identifiant (serveur MCP)."""
    ref = (ref or "").strip()
    if ref.isdigit() and (len(ref) > 6 or not allow_index):
        return ref, None
    if ref.isdigit():
        index = int(ref)
        if saved and 1 <= index <= len(saved):
            return saved[index - 1]["id"], saved[index - 1]["title"]
        r, threads = fetch_threads(ig, max(index, 1))
        if r["status"] != "ok":
            return None, r["message"]
        if 1 <= index <= len(threads):
            return threads[index - 1]["id"], threads[index - 1]["title"]
        return None, f"Pas de conversation n°{index}."

    q = ref.lstrip("@").lower()
    r, threads = fetch_threads(ig, 20 * SEARCH_PAGES)
    if r["status"] != "ok":
        return None, r["message"]
    for t in threads:                       # 1) @pseudo exact (discussion a deux)
        if not t["group"] and any(u["username"].lower() == q for u in t["users"]):
            return t["id"], t["title"]
    if ref.startswith("@"):                 # un @pseudo ne designe jamais un groupe
        return None, f"Pas de conversation récente à deux avec {ref}."
    exact = [t for t in threads if t["title"].lower() == q]
    if len(exact) == 1:                     # 2) nom exact
        return exact[0]["id"], exact[0]["title"]
    found = exact or [t for t in threads    # 3) debut du nom / d'un pseudo
                      if t["title"].lower().startswith(q)
                      or any(u["username"].lower().startswith(q) for u in t["users"])]
    if len(found) == 1:
        return found[0]["id"], found[0]["title"]
    if len(found) > 1:
        names = ", ".join(f"« {t['title']} »" for t in found[:5])
        return None, (f"Plusieurs conversations correspondent à « {ref} » : {names}. "
                      "Précise le nom, ou utilise l'identifiant (ou le numéro de « chat liste »).")
    return None, f"Aucune conversation récente ne correspond à « {ref} »."
